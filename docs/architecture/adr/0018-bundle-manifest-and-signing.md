# ADR 0018: Bundle manifest and signing

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): the extension trust policy this ADR's verifier reads (approved publishers, pinned roots, revocation
> lists) is owned by M5 from phase 3 and consumed by M14 in phase 5 (contracts C14; ruling R15).

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31)** (phase 0, 2026-10-29; revised 2026-10-29 in fix rounds 1–3). Settled on paper; built in phase 5 (task 7b), whose tests are named
below.

## Question

A template version *is* a bundle (6.12): one file that installs into a tenant, exports, and runs
standalone in app-runtime mode. What is the smallest manifest that does all three, how is the manifest
itself versioned and migrated, how are bundles signed (a publisher key held in the vault, or keyless
signing), when are signatures checked, and how are bundles published to Git and to an OCI registry?

## Must satisfy (verbatim)

From design section 12, "Bundle manifest":

> The smallest schema that installs, exports and runs standalone; versioned, with migrations between manifest versions

Related design lines (6.12):

> **Secret-free, with bindings.** A bundle never contains a secret.

> **Signed.** Every bundle is signed by its publisher; installing or running checks the signature and
> the declared permissions before anything runs. A publisher's signing key is kept in the vault and
> never leaves it; the platform signs on the publisher's behalf (unless the phase 0 bundle ADR picks a
> keyless signing approach).

> **Published to Git or a container registry.**

## Options considered

**Manifest format.** (a) Our own minimal JSON manifest with a JSON Schema per manifest version;
(b) reuse an existing package format (an OCI image config, a Helm-like chart, a Python wheel's
metadata). None of the existing ones describes bindings, permission declarations or settings forms,
so (b) would be our schema inside someone else's envelope. **Own manifest chosen.**

**Signing.**

1. **Publisher key in the vault; the platform signs on the publisher's behalf** (chosen). Ed25519 key
   per publisher tenant, private half encrypted under that tenant's key (ADR 0016), used only through
   an M3 `sign` operation. Verification needs only the publisher's public key, so it works offline, in
   app-runtime mode and on air-gapped installs. Cost: we run key rotation and revocation ourselves.
2. **Keyless (Sigstore: Fulcio certificates, Rekor transparency log; cosign or sigstore-python, both
   Apache-2.0).** No key to keep; strong public audit trail. Against it here:
   - the signer's identity is an OIDC identity; when the platform signs for a publisher, the identity
     would be the **platform's**, not the publisher's, which defeats "signed by its publisher";
   - entries in the public transparency log would publish metadata (names, digests, signer identity)
     of **private** templates, the first app among them;
   - Sigstore **can** verify offline against a pinned trusted root (and a bundled log inclusion proof),
     so offline use alone is not the objection; the two reasons above are. Keeping that pinned root
     current is the same distribution problem our own root has (below).
3. **cosign with a key pair** (key-based, OCI-native signatures). Good for the OCI channel only; Git
   publishing and in-platform installs would need a second mechanism.

## Decision

**Own JSON manifest (`oaf-bundle.json`), versioned by an integer `manifestVersion` with upgrade
functions in `oaf-kernel`; Ed25519 signatures by the publisher's vault-held key, in a DSSE envelope;
verified on install, on every run start and on every standalone start; the same signed bytes published
to Git or as an OCI artifact.**

### The bundle

A directory or `.tar` with `oaf-bundle.json` and the content files. The bundle's **identity** is
`sha256` of `oaf-bundle.json`'s exact bytes; the manifest's `sha256` entries cover every content file,
so the identity covers every byte. **Signatures are detached**: each is a separate file,
`<identity>.sig.json`, carried **beside** the bundle (beside the directory or archive; a separate
layer on OCI), never inside what it signs. A bundle may carry more than one signature (after a key
rotation). The manifest fields, all required unless marked:

| Field | Holds |
|---|---|
| `manifestVersion` | integer, `1` at first |
| `bundle` | `id` (`<publisher>/<name>`), `version` (semantic), `createdAt` |
| `publisher` | `id`, `keyId` of the signing key |
| `requires` | `platform` (version range), pinned `tools`, `nodeKinds` and `engines` versions (6.15: published versions stay pinned) |
| `contents` | each file: `path`, `kind` (`agent`, `workflow`, `settingsForm`, `uiSchema`, `migration`, `readme`, `changelog`), `sha256` |
| `bindings` | what a deployer must bind: connections (kind, purpose, required), providers (capabilities), runner labels |
| `permissions` | what the install screen shows: write/act tools, egress hosts, connection scopes, exposed webhooks and API entry points |
| `settings` | path of the settings form; each setting `buyerManaged` or `publisherManaged`, with defaults for new ones |
| `migrations` (optional) | ordered steps from earlier bundle versions, for settings and template-owned data |

Agents and workflows are the platform's own frozen definitions (M6, M8), one file each. No field is
of a secret type; export refuses any value marked secret and runs a scan for known secret values
before signing.

### Manifest versions

- Within one `manifestVersion` the schema is **closed**: an unknown field is refused, so a field this
  platform does not understand (a permission it would not show) cannot be silently ignored.
- A new field or meaning is a new `manifestVersion`. `oaf-kernel` holds pure upgrade functions
  `v1→v2→…`, tested on golden bundles of every version.
- A platform reads every version it knows by **verifying the signature over the original bytes
  first**, then upgrading in memory. It never re-signs a publisher's bundle. Export writes the newest
  version. A bundle newer than the platform is refused with "needs platform ≥ X".

### Signing

- **Key.** One Ed25519 key per publisher tenant, versioned, created by M3 when the tenant first
  publishes. The private half is stored like any secret (ADR 0016) and used only inside M3's `sign`
  operation; deleting the publisher tenant destroys it with the tenant key. The public half and its
  `keyId` are published in the catalogue.
- **What is signed.** A DSSE envelope whose `payloadType` is exactly
  `application/vnd.openagenticframework.bundle-identity.v1+json` and whose payload is
  `{"identity": "sha256:…", "bundle": "<id>", "version": "<version>"}`. The verifier **pins the
  `payloadType`** and refuses any other, so a signature made for another purpose (an extension
  package, ADR 0002, has its own type) cannot be replayed onto a bundle. Only the platform signs, only
  for a user allowed to publish in that tenant, and each signature is audited (M13).
- **Binding the signer to the bundle.** A valid signature is not enough; the verifier also requires,
  and refuses the bundle otherwise:
  - the payload's `identity` equals the sha256 of the manifest bytes being verified;
  - the payload's `bundle` and `version` equal the manifest's `bundle.id` and `bundle.version`;
  - the publisher key certificate's publisher id equals the manifest's `publisher.id` **and** the
    `<publisher>/` prefix of `bundle.id`, and its `keyId` equals `publisher.keyId`.
  So publisher P's valid key cannot vouch for a bundle that names publisher Q, and a signature over
  one bundle or version cannot be presented for another.
- **What a signature proves, plainly.** It proves **"the installation whose root key is R signed this,
  as publisher P"**. It does not prove that P's people approved it independently of that installation:
  the platform holds the key and signs on P's behalf (6.12). **On the hosted version, AInvirion runs
  the installation, so AInvirion could sign as any publisher there.** A publisher that needs a
  signature independent of the host publishes from its own self-hosted installation, with its own
  root (and, later, may add its own keyless or key-based signature).
- **The trust root.** Each installation has an **installation root key** (Ed25519, installation-scope
  vault secret, used only through M3). It signs **publisher key certificates** (publisher id, `keyId`,
  public key, validity), which travel beside the bundle's signature. A verifier accepts a signature
  only if its publisher key chains to a **pinned root fingerprint** and the key is valid and
  unrevoked:
  - an installation pins its own root automatically;
  - another installation's root (for example AInvirion's hosted catalogue, for a self-hosted buyer) is
    pinned by the operator from a fingerprint **obtained out of band** (published by the publisher,
    read over the phone, in the contract);
  - **app-runtime mode pins exactly one root fingerprint** in its deploy configuration (not a secret);
  - fingerprints are shown in the publishing installation's UI and in each verifier's install screen,
    so a person can compare them.
  The **approved-publisher rule** (6.12) applies on top: a chain to a pinned root is necessary, and the
  publisher must also be approved by the operator.
- **Rotation and revocation.** A new key version signs from then on; old versions keep verifying
  bundles they signed. A key revoked for compromise goes on a **revocation list signed by the root**.
  Connected installations fetch it and stop installing and running bundles signed by that key.
  **Revocation does not reach a standalone install until it updates its pinned configuration** (a new
  list or a new root); that is a stated limit, not a gap the platform closes.

### Checks

- **One verifier** in `oaf-kernel`, shared by bundles and extension packages (ADR 0002), with the
  trust root (pinned root fingerprints, revocation list, approved publishers) **passed in by the
  caller**: M14 on the platform, the app-runtime starter, and inside a box **supplied by the runner**
  as a read-only mount, never read from the bundle or package being checked.
- **Safe extraction.** Before any file is used, the archive is checked entry by entry, and the whole
  bundle is refused on any: `..` path segment, absolute path, symlink, hardlink, device, FIFO or other
  non-regular entry, duplicate path, or **any file not listed in `contents`** (and any listed file
  missing). Extraction writes only regular files under a fresh directory; digests are checked against
  `contents` before parsing.
- **Install:** the above, signature, chain to a pinned root, unrevoked key, approved publisher, every
  file's digest, `requires` against this platform, then the permissions screen from `permissions`,
  before anything is created.
- **Every run start** (M9 asks M14): the installation's stored manifest signature and the digests of
  the template-owned definitions this run uses. Ed25519 verification and a few hashes cost well under a
  millisecond. A buyer-edited item (6.12 conflict) is no longer template-owned and runs as the
  tenant's own definition, marked as such.
- **App-runtime start:** the full install check, every time.

### Publishing

- **Git:** the bundle directory committed as plain files, the same bytes, so the Git-native export
  (6.12) is the same format.
- **OCI:** an artifact with `artifactType: application/vnd.openagenticframework.bundle.v1+tar`, one
  layer holding the bundle tar and separate layers for each signature and publisher key certificate
  (detached, never inside the bundle tar), pushed by digest. A registry signature (cosign) may be
  added later; the platform does not rely on it.

### ADR 0002's four requirements

ADR 0002 is accepted on condition that this ADR meets four requirements. Each is met:

| ADR 0002 requirement | How 0018 meets it |
|---|---|
| 1. A **detached** signature over a **content digest**, never stored inside what it signs | DSSE over the identity digest, in a separate `<identity>.sig.json` beside the bundle or package |
| 2. **One verifier** for bundles and extension packages | One kernel verifier; each artifact type has its own pinned `payloadType` |
| 3. Verification inside a box against a **trust root supplied by the runner** | The verifier takes the trust root as input; in a box the runner mounts it read-only |
| 4. The **approved-publisher rule** of 6.12 decides which signers are trusted | Chain to a pinned root is necessary; operator approval of the publisher is also required |

## How the decision meets each clause

| Clause | How |
|---|---|
| The smallest schema that installs | `contents`, `bindings`, `settings`, `permissions` and `requires` are each read by install; nothing else is required |
| exports | Export writes the same manifest from the frozen definitions and signs it |
| runs standalone | App-runtime mode needs only the bundle, its bindings and trusted public keys |
| versioned | `manifestVersion`, closed schema per version |
| with migrations between manifest versions | Kernel upgrade functions applied after verification, tested on golden bundles |
| Secret-free (6.12) | No secret-typed field; export refuses secret values and scans before signing |
| Signed, checked on install and running; key in the vault, platform signs (6.12) | Ed25519 key in the vault, M3 signs; publisher keys chain to a pinned installation root; checks on install, run start and standalone start; what the signature proves is stated plainly |
| Published to Git or a container registry (6.12) | Same bytes to Git and as an OCI artifact |

## What this does not settle

- The JSON Schema text of version 1 (phase 5 task 7b writes it with M6 and M8's definition formats).
- Whether to add keyless or cosign signatures for public catalogue entries when the marketplace opens.
- How quickly a revocation reaches standalone installs: only when their pinned configuration is
  updated (see *Rotation and revocation*); an optional periodic fetch for standalone installs that may
  reach the network is a later choice.
- Rotation of an installation root key (all publisher certificates re-issued; verifiers re-pin).
- The OCI client library; a small own client over the distribution API is enough.

## Consequences

- **M14:** manifest, export, install checks, run-start check, Git and OCI publishing.
- **M3:** per-publisher signing keys, the installation root key, and a `sign(scope, keyId, digest)`
  operation that never returns a key.
- **`oaf-kernel`:** manifest schemas per version, upgrade functions, golden bundles.
- **M9:** the run-start check call. **M16:** the permissions screen from `permissions`.
- **Phase 5 tests:** a changed byte fails verification and does not run; an exported bundle contains
  no planted secret; a bundle runs on a clean host with the builder's network blocked; **one refusal
  test each** for a `../` entry, an absolute path, a symlink, a hardlink, a device entry, a FIFO, a
  duplicate path and an unlisted file; a signature with a different `payloadType` is refused; a
  publisher key that does not chain to a pinned root is refused; a chained key whose publisher is not
  approved is refused; a revoked key is refused on a connected install; and one refusal test each for
  the binding rules: payload `bundle` differs from `bundle.id`, payload `version` differs from
  `bundle.version`, certificate publisher differs from `publisher.id`, certificate publisher differs
  from the `bundle.id` prefix, certificate `keyId` differs from `publisher.keyId`.
