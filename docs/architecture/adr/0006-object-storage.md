# ADR 0006 — Object storage (M18)

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): A2's `job`
> credential is widened from "live-tenant sweeps only" to every piece of tenant-scoped background work,
> admitted per module by pinned policies (contracts C5, C30; Task 11 job-credential ruling); rule 6's
> links are bound to their issuing credential and redeemed as a `file_link` credential confined to one
> file row (C47 as replaced by C56, C68), with uploads completed by M18's own definer (C72); rule 7's
> installation key also seals small installation values (C34), and M3 runs only in `oaf-api` (C49). A1–A6
> below are applied: A1, A2, A3, A6 in ADR 0014; A4 in ADR 0016; A5 in design 6.3.

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31).** Paper ADR, 2026-10-29, revised in fix
rounds 1–5. No spike. It supplies the **storage** part of ADR 0014's clause, which 0014 left as
design; the phase 1 and 2 isolation suites show it. Its amendments to ADRs 0014 and 0016 and to the
design (A1–A6 under *Consequences*) were applied on 2026-10-29.

## Question

Where do the bytes of stored files live — workflow file references, run artifacts, knowledge uploads,
workspace snapshots, extension archives (ADR 0002) — and how does storage enforce the tenant wall?

Context from the design and earlier ADRs:

- M18 owns every stored file: it keeps the metadata, stores the bytes "in object storage under the
  tenant's prefix", and issues short-lived upload and download links after checking the caller can
  see the owning run, agent or workflow (6.10). Retention deletes unpinned files with their run; a
  sweeper removes anything unreferenced (6.10). Node outputs over 10 MB go by reference (6.8).
- Backup covers Postgres, object storage and the master-key backup together (6.15).
- ADR 0014: "No single bug crosses the wall: database, storage, API and runner each enforce it." Its
  storage note (design only): keys under `tenants/<tenant_id>/...`; the adapter takes the tenant from
  the database-derived value and refuses a key whose prefix differs from the API-resolved tenant;
  presigned URLs scoped to the prefix where the backend allows; local paths confined. A box holds no
  database or storage credential and reaches data only through the API.
- ADR 0016: per-tenant data keys under a master key, with an `encryptions` counter; deleting a tenant
  destroys its keys (point 5); backups close after P + R days (hosted P + R + W) (points 6, 6a).
- Installation settings' secrets live "in the vault under the installation, not a tenant" (6.2).

## Must satisfy

From design section 12, verbatim:

> Local disk on one machine, S3-compatible (DigitalOcean Spaces) when hosted

And from section 12, "Tenant isolation mechanism", for the storage layer:

> No single bug crosses the wall: database, storage, API and runner each enforce it

## Options considered

> **Amended.** This decision was taken while the platform was AGPL-3.0. The platform is
> Apache-2.0, so the "(compatible)" note on MinIO below no longer holds: an AGPL-3.0 work
> cannot ship as a default component of an Apache-2.0 distribution. Garage, named under
> option 1, is AGPL-3.0 and is ruled out for the same reason. SeaweedFS (Apache-2.0) is not.
> The options are left as they were written, because they record what was weighed at the time.

1. **A local-disk adapter and an S3-compatible adapter behind one interface.** Local disk is a
   directory on a named volume, no extra service. The S3 adapter speaks the S3 API, so it works with
   DigitalOcean Spaces, AWS S3 and any S3-compatible server. Dependency: `boto3` / `botocore`
   (Apache-2.0, AWS-maintained) or `aiobotocore` (Apache-2.0). Trade-off: two adapters to keep
   equivalent, held together by one contract suite.
2. **MinIO everywhere.** One S3 API in every install, AGPL-3.0 (compatible). But it adds a service to
   `docker compose up`, with its own credentials, volume and upgrades, where a directory serves. Its
   community edition narrowed what it distributes during 2025 (admin console removed, changes to
   prebuilt releases announced); the current state was not re-verified, itself a maintenance risk for
   a default component. Garage (AGPL-3.0) and SeaweedFS (Apache-2.0) remain targets for option 1.
3. **Bytes in Postgres** (`bytea` or large objects). RLS would cover the bytes, one backup. Rejected
   for size: snapshots and artifacts would bloat the WAL, replicas and every backup and restore drill.

## Decision

**Option 1: one `ObjectStore` interface with a local-disk adapter (the default on one machine) and an
S3-compatible adapter (DigitalOcean Spaces when hosted). Only M18 holds an adapter. The tenant wall is
enforced by four independent mechanisms, not by the prefix.**

1. **The interface** (in `oaf-kernel`, M18's contract): `put` (streaming), `get` (streaming, with
   ranges), `head`, `delete`, `list(prefix)` for the sweeper.
2. **Two scopes, and keys never built from caller input.** *Tenant scope:*
   `tenants/<tenant_id>/<file_id>`, `file_id` a random UUID M18 generates; everything a tenant or a
   run owns lives here. *Installation scope:* `installation/<kind>/<id>` for objects no tenant owns
   (signed extension archives and signatures by identity digest, ADR 0002; built-in packages; rule 8).
   File names, owners and paths given by callers are metadata only.

**Enforcement of the tenant wall** — a bug in any one of these is caught by another:

3. **Bytes are reached only through a metadata row under RLS.** Every read, link and delete starts by
   loading the file's M18 row in the request's transaction. Another tenant's row is invisible
   (ADR 0014), so a wrong file id yields "not found" before any storage call. No operation takes an
   object key from a caller.
4. **Two independent tenant sources must agree.** Each adapter call carries the **resolved tenant**
   and M18 reads the **database-derived tenant** (`oaf.current_tenant()`, ADR 0014) in the same
   transaction. The resolved tenant is the one the API resolved from the request's credential; under
   a job credential (A2) it is the tenant the worker read from the dequeue result. The adapter refuses
   the call unless the two are equal **and** the key starts with `tenants/<that tenant>/`. On local
   disk it also resolves the path and refuses `..`, symlinks (`O_NOFOLLOW`) and anything outside the
   tenant's directory.

   **One exception to rules 3 and 4: the purge of a deleted tenant** (rule 10). That tenant has no
   rows and no credential left, so the purge uses a separate delete-only adapter operation,
   `purge_prefix(tenant_id)`. It accepts a tenant id only from `oaf.claim_tenant_purge()`, re-checks
   the claim's predicate in the same transaction, never reads bytes, never touches `installation/`
   and calls no M3 operation. No other path reaches it.
5. **Every tenant object is encrypted with the owning tenant's key.**
   - Each file gets its own random data key, used for that one object only. Bytes are encrypted in
     fixed-size AES-GCM segments; a segment's nonce is its segment number (unique, since the key
     encrypts one object once), and its associated data binds tenant id, file id, segment number and a
     final-segment flag, so a segment cannot be moved, reordered or cut off.
   - **M3 owns the wrapped file keys** (Ruling, fix round 2: a dependency that blocks deletion lives
     inside the owning module, never as a cross-module foreign key; as in ADR 0010):
     `file_keys(tenant_id, file_id, key_version, wrapped_key)`, with an intra-M3 foreign key
     `(tenant_id, key_version)` → `tenant_keys` **`ON DELETE RESTRICT`**, like `secrets`. **M18 stores
     only `(tenant_id, file_id)`.**
   - **M3's contract** gains four operations, **none with a tenant parameter** (the tenant is derived
     under ADR 0014, as for every contract call, 8.2): `create_file_key(file_id)` returns the
     plaintext key for one write; `unwrap_file_key(file_id)`; `delete_file_key(file_id)`;
     `list_file_keys(created_before)` returns `(file_id, created_at)` only, never key material.
   - **Inside M3:** wrap associated data `oaf/file-key/v1 \0 tenant_id \0 file_id \0 key_version`;
     **every wrap counts against the tenant key's `encryptions` counter** (0016 point 1); segment
     encryption does not. At 1 million files a day a tenant key reaches 2^32 in about 12 years, so for
     file-heavy tenants the counter and the rotation it triggers are the real guard. **Tenant-key
     rotation** (0016 point 4) re-wraps `file_keys` rows, one per transaction; bytes are not
     re-encrypted.
   - **Cost:** opening a file is one in-process M3 call (a row read and an unwrap; M3 and M18 both run
     in `oaf-api`), and M3's data-key cache (0016) applies; not measured.
   - A bug that serves tenant A another tenant's object hands it ciphertext that will not decrypt under
     A's key, and M3 will not unwrap another tenant's file key for A.
6. **Links point at M18, not at the bucket.** Upload and download links are short-lived (minutes),
   signed by the platform, bound to one file id, one method, the caller's tenant and, for uploads, a
   maximum size — 6.10's "short-lived upload and download links". M18 streams the bytes, encrypting or
   decrypting on the way. There are **no presigned bucket URLs** (A1). Downloads carry
   `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`, so an uploaded HTML file
   cannot run on the API's origin.
7. **The bucket credential is an installation secret**, unwrapped only by M18; boxes and browsers never
   get it, and the bucket is private with no public access. M18 joins the 6.3 table (A5). ADR 0016
   keys everything by tenant, so installation secrets get their own storage in M3, built the same way:
   - **`installation_keys(key_version, master_key_id, wrapped_dek, encryptions)`**: a versioned
     installation data key, wrapped by the master key with associated data
     `{"purpose":"oaf/installation-key/v1","key_version"}`. The current version is the column
     **`active_installation_key_version` on 0016's `vault_state` singleton row** (A4). The first
     installation key is created with the first master key, at first-run step 3 (6.15). Tenant
     deletion never touches it.
   - **`installation_secrets(secret_id, key_version, nonce, ciphertext)`**, intra-M3 foreign key
     `key_version` → `installation_keys` **`ON DELETE RESTRICT`**. AES-256-GCM under the installation
     key, fresh random nonce, associated data `oaf/installation-secret/v1 \0 secret_id \0 key_version`;
     every encryption increments the key's `encryptions` counter (0016's block allocation).
   - **Wrap lock.** Encrypting an installation secret, or wrapping an installation key, first reads
     `vault_state` (`active_key_id`, `active_installation_key_version`) **`FOR SHARE`** — the same
     lock as 0016 point 3b — so it serialises with master-key activation and with installation-key
     rotation, which updates the column under `FOR UPDATE`.
   - **Rotation** follows 0016 point 4: insert the new version and move the column in one transaction;
     re-encrypt each installation secret in its own transaction; delete the old version, which the
     foreign key refuses while any secret still uses it.
   - **Read path.** No tenant role (`oaf_app`, `oaf_worker`, `oaf_auth`) has any privilege on either
     table, and they carry no `tenant_id` and sit outside tenant RLS. M18 and M13 read a secret only
     through the definer function **`oaf.read_installation_secret(secret_id)`**, owned by a minimal
     `NOLOGIN` role holding `SELECT` on these two tables only, and executable only by the service
     roles of the identities 6.3 names (M18 for the bucket credential, M13 for email delivery). It
     returns the ciphertext with its wrapped key; M3 code in the caller unwraps it. Each call is
     audited. The function, its owner and its grants are on 0014's allowlist and pinned by its guard
     (A3).
8. **Installation scope wall.** Installation objects have metadata rows in an installation table with
   no `tenant_id`, outside tenant RLS. Writes only through operator-authorised paths (extension install
   by M5 on an operator's request, platform upgrades); no tenant credential can write there. Reads only
   for box start: M18 serves an archive to a run only if the run's pinned packages name that identity
   digest, and the box executor recomputes the digest and checks the signature (ADR 0002). These
   objects are signed code, not tenant data, so integrity rests on digest and signature, not on a
   tenant key. An extension private to one tenant is stored in that tenant's scope instead.

**Lifecycle:**

9. **Write, delete and sweep.**
   - **Write order:** `create_file_key` → M18 writes the encrypted bytes → M18 writes its row. A crash
     leaves at most a key and bytes with no row.
   - **Delete:** the row becomes a tombstone in the same transaction. **Bytes are deleted only by the
     sweeper after a grace period longer than the longest backup window** (default 24 h; the backup
     command records its window and fails loudly if it exceeds the grace); the sweeper then calls
     `delete_file_key`. Backups take Postgres (M18 rows and M3 keys together) first, then objects, so
     a row in a database backup always has its key and bytes in the backup. Versioned buckets were not
     chosen because local disk has no equivalent.
   - **Sweep jobs (live tenants).** A scheduled definer function, `oaf.enqueue_sweep_jobs()`,
     enqueues one sweep job per live tenant, the tenant taken from the tenants table, never an
     argument. A worker takes each through `oaf.dequeue_job()`, which for a non-run job mints a
     short-lived **job credential** for the job's tenant (A2). Every M18 and M3 call in the job runs
     under it, so no sweeper role sees every tenant. **Reconciliation** in the same job: among file
     keys older than the grace (`list_file_keys`) and objects under the tenant's prefix, a key or an
     object is deleted **only if it has no row and no tombstone**; every other key and object is
     kept. After a restore, the same pass clears orphans.
   - **Installation sweep.** An installation-scoped maintenance job of M18's maintenance role (rule 10),
     not an `oaf.jobs` row with a tenant; it touches only `installation/`.
10. **Tenant deletion honours the same grace.**
    - **M2's deletion transaction** destroys the tenant's secrets, `file_keys` and every key version
      in M3 (0016 point 5), so every live object of the tenant is unreadable at commit. It also
      removes the tenant's queued jobs and unexpired credentials, so neither blocks the delete (A6).
      Before the credentials go, it calls the definer `oaf.enqueue_tenant_purge()`, which takes the
      tenant id from the deleting credential's derived tenant (never an argument) and inserts a row
      in M18's **`tenant_tombstones(tenant_id PK, deleted_at, attempts, last_error)`**. That table has
      **no foreign key to `tenants`** and no tenant-role privilege, so it outlives the tenant row;
      nothing goes into `oaf.jobs`. Tenant creation refuses an id that has a tombstone, so ids are
      never reused.
    - **The purge is installation-scoped maintenance, outside the tenant job and credential
      machinery.** An M18 maintenance role calls `oaf.claim_tenant_purge()`, a definer owned by a
      minimal `NOLOGIN` role (`SELECT`/`UPDATE` on `tenant_tombstones`, `SELECT` on `tenants`) and
      executable only by that maintenance role. It returns one tenant id, `FOR UPDATE SKIP LOCKED`,
      only when `deleted_at` plus the grace is past **and** no `tenants` row with that id exists. The
      worker runs `purge_prefix(tenant_id)` (the exception under rule 4), then
      `oaf.complete_tenant_purge(id)` deletes the tombstone. Bytes are ciphertext under a destroyed
      key from deletion onwards; the grace only keeps them consistent with backups.
    - **A failed or stalled purge never blocks tenant deletion**, which has already committed. A
      failure increments `attempts` and records `last_error`; the purge is retried, and platform
      health alerts once `deleted_at` + grace + 1 day has passed with the tombstone still present.
    - **Backups.** A restore of a pre-deletion backup within R brings back the tenant's rows and bytes
      together; both are unreadable once the tenant key is gone — when the master key that wrapped that
      backup is destroyed, **P + R days self-hosted, P + R + W hosted** (0016 points 6, 6a). The
      deletion screen states that bound.
11. **Configuration:** `docker compose up` uses local disk on a named volume with no settings; the
    hosted install sets an endpoint, bucket and the credential of rule 7. Moving between them is a copy
    of the object tree plus a setting change.
12. **One contract suite** runs against both adapters (and the fake), including the refusals of rule 4
    and the installation-scope rules of rule 8.

## How the decision meets each clause

| Clause | How | Evidence |
|---|---|---|
| Local disk on one machine | Local-disk adapter, default in compose, no extra service (rules 1, 11) | design — not measured |
| S3-compatible (DigitalOcean Spaces) when hosted | S3 adapter by endpoint, bucket and an installation secret (rules 1, 7, 11) | design; Spaces compatibility of the calls checked in the contract suite |
| Storage enforces the wall (ADR 0014) | RLS on the metadata row (3); resolved and derived tenants must agree with the key (4); per-tenant encryption with bound associated data (5); links only through M18 (6); keys never from callers (2); installation scope read only by digest-pinned box starts (8) | design; RLS measured in ADR 0014 |
| Tenant deletion destroys its key (ADR 0016) | Live objects unreadable at commit; bytes purged after the grace; backups within P + R (hosted P + R + W) (rule 10) | design, on 0016's mechanism |

## What this does not settle

- **Segment size, key-cache rules and the cost of per-file key unwrapping**: M18 with M3, phase 2.
- **Whether DigitalOcean Spaces keys can be limited to one bucket**, as defence in depth. Not verified.
- **Retention and pinning in detail**, quotas per tenant, the exact grace period: M18 and M9.
- **The write path for installation secrets** (operator settings and first run, M17): a definer
  function under the same allowlist as A3, specified with M17.
- **Who may install extensions** (operator only, or tenant admins into tenant scope): M14 and M2
  (ADR 0002).
- **Direct presigned bucket links** for some file kinds, if M18's bandwidth proves too costly: a later
  ADR, which must state what replaces rules 5 and 6 for them.
- The exact async S3 client library.

## Consequences

**Amendments to record in the architecture document** (applied 2026-10-29: A1, A2, A3 and A6 in ADR
0014's *Amendments*, A4 in ADR 0016's, A5 in design 6.3; A2 as widened by contracts C5 and C30):

- **A1 — ADR 0014, storage note:** narrowed to "no presigned bucket URLs; every link points at M18"
  (rule 6).
- **A2 — ADR 0014, job credential, for sweeps of live tenants only:** `oaf.dequeue_job()` mints, for
  a non-run job, a short-lived `oaf.credentials` row of new kind **`job`**, tenant from the job row.
  The credential `kind` check gains `job`; the RLS policies of M18's file tables and M3's `file_keys`
  admit `job` credentials, and no other table's policy does. It is not a full-scope kind and cannot
  mint keys or enqueue. Under it, rule 4's resolved tenant is the tenant from the dequeue result
  (rules 4, 9). A deleted tenant's purge does not use it (rule 10).
- **A3 — ADR 0014, definer allowlist and guard:** add, keyed by signature with their grants and
  owners: `oaf.read_installation_secret(uuid)` (owner: a minimal `NOLOGIN` role with `SELECT` on the
  installation key and secret tables; executable by the M18 and M13 service roles only);
  `oaf.enqueue_sweep_jobs()` (scheduler); `oaf.enqueue_tenant_purge()` (M2's deletion);
  `oaf.claim_tenant_purge()` and `oaf.complete_tenant_purge(uuid)` (executable by the M18
  maintenance role only). The three purge functions are owned by a minimal `NOLOGIN` purge role with
  `SELECT`/`UPDATE` on `tenant_tombstones` and `SELECT` on `tenants`, plus `INSERT` for the enqueue
  and `DELETE` for the completion. Both new owner roles join the guard's permitted owners
  (rules 7, 9, 10).
- **A6 — ADR 0014 and M2, tenant deletion:** M2's deletion transaction removes the tenant's queued
  `oaf.jobs` rows and unexpired `oaf.credentials` rows (both reference `tenants`), after calling
  `oaf.enqueue_tenant_purge()`; tenant creation refuses an id with a tombstone (rule 10).
- **A4 — ADR 0016:** `installation_keys` are covered by point 3 (master-key rotation re-wraps them,
  same skip-and-report rule), point 3a (the zero-row count includes them) and point 3b (their wraps
  take the `vault_state` `FOR SHARE` lock); `vault_state` gains `active_installation_key_version`; the
  first installation key is created with the first master key (rule 7).
- **A5 — Design 6.3:** add "M18 Files & artifacts: the installation's object-storage credential" to the
  table of services that use a secret outside a run (rule 7).

**Modules:**

- **M18 / `oaf-kernel`:** the `ObjectStore` interface, file metadata contract, link format and a fake;
  the contract suite covers both adapters, both scopes and the refusals.
- **M18 / `oaf-api`:** both adapters, streaming encryption, link signing, tombstones, live-tenant sweep
  jobs, the maintenance role running tenant purges and the installation sweep, `purge_prefix`,
  object backups with the backup command (M17); no key material at rest. **Cost:** every upload
  and download passes through M18, so it carries the full transfer bandwidth and the AES-GCM work, and
  large snapshots hold a connection for their whole transfer; M18 needs its own scaling and timeouts.
  Not measured.
- **M3:** `file_keys` and the four file-key operations (rule 5); `installation_keys`,
  `installation_secrets` and `oaf.read_installation_secret` (rule 7); A4 in its master-key code.
- **M2:** tenant deletion writes the tombstone, removes queued jobs and credentials, and refuses
  tombstoned ids at creation (rule 10, A6).
- **M9:** schedules `oaf.enqueue_sweep_jobs()`; dequeues live-tenant sweep jobs under A2.
- **Boxes (M9, M10):** artifacts and snapshots only through the API with the run token; never storage
  credentials. Box start fetches extension archives through M18 (rule 8).
- **M17 / platform health:** the backup command records its window; the restore drill checks that every
  file restores and decrypts; a tombstone past `deleted_at` + grace + 1 day alerts (rule 10).
- **`compose.yaml`:** one named volume for objects; no storage service.
