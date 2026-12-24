# M18 — Files & artifacts (contract)

| | |
|---|---|
| Module | M18 Files & artifacts |
| Repository | `oaf-api` (design 8.5); the `ObjectStore` interface, link format and fake in `oaf-kernel` |
| Owning phase | 2 |
| Kind | **Full contract** |
| ADRs implemented | 0006 (adapters, scopes, the four wall mechanisms, encryption with M3-held file keys, links through M18, installation scope, tombstones, sweeps, tenant purge, amendments A1–A6), 0014 (RLS; storage note as narrowed by A1), 0002 rule 4 and 0018 (extension archives and signatures by identity), 0005 (knowledge source files), 0010 (schema `m18_files`; M3 owns the file keys) |
| Design | 6.10 (files and artifacts, retention, pinning), 6.8 (outputs over 10 MB by reference), 6.6 (workspace snapshots), 6.15 (backups include object storage), 8.1 |
| Rulings that bind this module | R5, R6, R10, R17, R27, R33, R38, T9, T14, T16 — the 10 of the 120 phase 0 rulings that this contract cites, in ID order. Their wording is in [`../rulings.md`](../rulings.md) and they are grouped by theme in [`../README.md`](../README.md) section 7. The list is what this file cites, not a claim that nothing else bears on the module. |

## Depends on

| Call | Why |
|---|---|
| `M01.authorize` | "the caller can see the owning run, agent or workflow" before any link (6.10; rules 2) |
| `M09.get_run` | building the `Target` for a run-owned file: M01's "who sees a run" rule needs the run's starter and parents, which are M9's data (fix I17) |
| `oaf.redeem_file_link(uuid, text)` (proposed definer; **M18's own**, written and migrated by M18; owner **`m18_link_lookup`**, `NOLOGIN BYPASSRLS` with `SELECT` on `m18_files.file_links` **only** and `EXECUTE` on `oaf.mint_file_link_credential` — no `UPDATE` anywhere (Ruling (2026-10-29) T9, which replaces the m4-6 owner `m18_files_link_redeemer`); rulings R27, R33) | a signed link is presented with no bearer credential: the definer, keyed on M18's own `file_links` row, verifies the link's secret inside the function and asks M1 for a `file_link` credential reaching that one file and method (fix I16; fix round 2). Every later step runs under that credential with RLS |
| `oaf.mint_file_link_credential(uuid, uuid, uuid, uuid, text, timestamptz)` (M1's definer, called only by the redeem definer's owner; fix round 3 adds the link row's tenant; Ruling (2026-10-29) T9 adds the link id, binding the credential to its link and making a `PUT` link single use) | M1 refuses unless the issuing credential's tenant equals the link row's tenant, checks the issuing credential is live by its non-secret `credential_id` and mints the one-request `file_link` credential (R27); M18 never reads `oaf.credentials` |
| `M03.create_file_key`, `M03.unwrap_file_key`, `M03.delete_file_key`, `M03.list_file_keys` | per-file data keys; names from ADR 0006 rule 5 |
| `M03.read_installation_secret` — the `oaf.read_installation_secret(uuid)` definer plus M3's unwrap code | the bucket credential (ADR 0006 rule 7, A3); the link-signing key (see Open questions 1) |
| `M09.get_run_pins` | serve an extension archive to a run only if the run's pins name its identity digest (ADR 0006 rule 8) |
| `oaf.claim_tenant_purge()`, `oaf.complete_tenant_purge(uuid)` (definers in M01's `oaf` schema) | purge of a deleted tenant's bytes (ADR 0006 rule 10, A3) |
| `oaf.tenant_id_tombstoned(uuid)` (definer in M01's `oaf` schema) | `is_tenant_id_tombstoned` for M2 (ADR 0006 A6) |
| `M13.record_audit` | audit of every change, and of each bucket-credential read (ADR 0006 rule 7) |
| `M13.record_installation_audit` | installation-scope objects and maintenance (ruling R5), called with `ctx=None` (installation scope; M13 accepts no credential on it) |

## 1. Owns

Schema `m18_files` (ADR 0010). Tenant tables have RLS enabled and forced. **Tables whose pinned policy
admits the `job` credential** (ADR 0006 A2 and the ruling of 2026-10-29; for Task 12): `files` (the
sweep job; M11's email-intake job storing attachments) and `outbox`. `file_links` does not admit
`job` (a job never issues a link). **The only tables whose policies admit a `file_link` credential are
`files` and `outbox`** (fix round 3, ruling on R27; Ruling (2026-10-29) T9): `files` for the one row whose `id` equals the
credential's `file_id` (`oaf.current_file_link()`) — read under a `GET` link, read and update under a `PUT`
link — and `outbox` for inserting rows about that one file only, each by a pinned literal. Under a
`file_link`, every other row of `files`, every other outbox row and every other tenant table is invisible at
the database, whatever the application does. **How** (amended 2026-11-16, oaf-api#404): every other tenant
wall, and every read policy that admitted the kind, carries `(SELECT oaf.current_credential_kind()) IS DISTINCT FROM 'file_link'`.
M3's `tenant_keys` and `tenant_key_state` admit no link either (amended 2026-11-16, oaf-api#405): the
upload's key is made under the link, and M3 reads and counts the tenant's current key for it through its
definer `m03_vault.current_key_for_link(integer)` (README A168), not under the link. M9's,
M10's and M11's tables get the clause from their own repositories' migrations (oaf-orchestrator#43,
oaf-runner#55). `file_links` itself admits no `file_link`. `file_links.issuing_credential_id`
defaults to `oaf.current_credential_id()` and no application role may insert or update that column.
Every other module lists its own job tables the same way
(`contracts/README.md`).

| Table / storage | Holds |
|---|---|
| `files` (tenant) | `(tenant_id, id)`, owner (the nine `OwnerRef` kinds: `run`, `agent`, `workflow`, `trigger`, `installation`, `template`, `tenant_export`, `extension_package`, `openapi_import`; owner id), name, content type, size, digest, state (`pending`, `stored`, `tombstoned`), `pinned`, `pinned_by`, `expires_at` (from the owner's retention, null = no expiry), `deleted_at` (tombstone), `installation_id`, created, `write_key` (null, or the writer's idempotency key; unique per `(tenant_id, owner kind, owner id)` among rows that are not tombstoned; amended 2026-11-28, OpenAgenticFramework#655). **Names, owners and paths given by callers are metadata only** (ADR 0006 rule 2). M18 stores only `(tenant_id, file_id)` for the key; the wrapped key is M3's |
| `file_links` (tenant) | one row per issued link: id (a **random uuid**, unguessable; fix round 5), file id, method, max size (uploads), expiry (**at most 15 minutes** after issue, fix round 2), **`issuing_credential_id`** (M1's non-secret `credential_id`, never the hash or value; ruling R27), **`secret_hash`** (sha256 of a 256-bit random link secret, fix round 2). No `used` or `redeemed_credential_id` column (removed by Ruling (2026-10-29) T9): the redeem definer's owner can only read this table, and single use of an upload link is enforced by M1, which mints at most one `file_link` credential per `PUT` link (the credential records its link id). The URL carries the link id, the secret and the signature only |
| `installation_objects` (installation) | no `tenant_id`, outside tenant RLS: kind (`extension_archive`, `extension_signature`, `builtin_package`), identity digest, size. Written only through operator-authorised paths (ADR 0006 rule 8) |
| `tenant_tombstones` | `(tenant_id PK, deleted_at, attempts, last_error)`; **no foreign key to `tenants`**, no tenant-role privilege; written by `oaf.enqueue_tenant_purge()` in M2's deletion transaction; read and deleted only by the purge definers (ADR 0006 rule 10) |
| `outbox` | this module's events, written in the transaction of the change (ruling R10); installation-stream rows (`file.tenant_purge.stalled`) carry no tenant |
| Object storage | tenant scope `tenants/<tenant_id>/<file_id>`; installation scope `installation/<kind>/<id>`; keys are never built from caller input. Local disk on a named volume (default) or an S3-compatible bucket (DigitalOcean Spaces when hosted), private, no public access (ADR 0006 rules 2, 7, 11) |

## 2. Internal interface

`oaf_kernel.contracts.m18`; internal paths `/internal/m18/v1/…`. M18 runs in `oaf-api`, so most callers
use the in-process implementation; the HTTP adapter serves `oaf-orchestrator`, `oaf-triggers` and
`oaf-runner`.

### Models (summary)

- `OwnerRef(kind: Literal["run","agent","workflow","trigger","installation","template","tenant_export",
  "extension_package","openapi_import"], id: str)` — the last five for M14 bundles (phase 5), M2's owner
  export (phase 2), M5's tenant-private extension archives (phase 3) and OpenAPI documents (phase 4).
- `FileMeta(id, owner, name, content_type, size, state, pinned, expires_at, created_at)`.
- `Link(url, method: Literal["GET","PUT"], expires_at)` — a `file_links` row bound to one file id, one
  method, the caller's tenant, **the issuing credential** (by its non-secret `credential_id`) and, for
  uploads, a maximum size; **at most 15 minutes** long (ADR 0006 rule 6; fix round 2). Revoking the
  issuing credential (logout, key revocation, run end) kills its links. The owner permission is checked
  at issue only; a person who loses access keeps a link they already hold for at most those 15 minutes
  (minor m-9, accepted for that bound).
- `Target` for the permission check (fix I17): a run-owned file builds `Target(kind="run", id,
  started_by, parents)` from `M09.get_run` (under the caller's credential; "not found" there is "not
  found" here); an agent- or workflow-owned file names the agent or workflow, whose creator and shares
  M01 keeps (`register_resource`); `trigger`, `installation`, `template` owners are checked against
  the owning module's action (`trigger.read`, `installation.read`, `template.read`); `tenant_export` is
  owner-only; `extension_package` and `openapi_import` need M5's `tool.read`.

### Files

```python
class Files(Protocol):
    async def create_file(self, ctx: TenantContext, owner: OwnerRef, name: str, content_type: str, max_size: int,
                          write_key: str | None = None) -> tuple[FileMeta, Link]:
        """Reserve a file for an owner the caller can see and return its upload link. With a
        `write_key`, a repeat reserves the same file (*Amendments (2026-11-28,
        OpenAgenticFramework#655)*)."""
        # Kinds: session, api_key, run (owner must be the caller's own run), delegation. Callers: oaf-api.
    async def store_file(self, ctx: TenantContext, owner: OwnerRef, name: str, content_type: str, data: AsyncIterator[bytes]) -> FileMeta:
        """Store bytes streamed by a platform module (outputs over 10 MB, snapshots, attachments)."""
        # Kinds: session, api_key, run, job (M11's email-intake job, ruling R6). Callers: oaf-api,
        # oaf-orchestrator, oaf-triggers.
    async def get_file(self, ctx: TenantContext, file_id: str) -> FileMeta:
        """One file's metadata; another tenant's file is "not found"."""
    async def list_files(self, ctx: TenantContext, owner: OwnerRef, page: PageParams) -> Page[FileMeta]:
        """An owner's files, e.g. a run's artifacts."""
    async def open_file(self, ctx: TenantContext, file_id: str, byte_range: tuple[int, int] | None) -> AsyncIterator[bytes]:
        """Stream decrypted bytes to a platform module."""
    async def issue_download_link(self, ctx: TenantContext, file_id: str) -> Link:
        """A short-lived download link pointing at M18, after the owner permission check."""
    async def issue_upload_link(self, ctx: TenantContext, file_id: str) -> Link:
        """A fresh upload link for a pending file."""
    async def pin_file(self, ctx: TenantContext, file_id: str) -> FileMeta:
        """Keep a file past its owner's retention."""
    async def unpin_file(self, ctx: TenantContext, file_id: str) -> FileMeta:
        """Let a file follow its owner's retention again."""
    async def delete_file(self, ctx: TenantContext, file_id: str) -> None:
        """Tombstone a file now; bytes and key go after the grace period."""
    async def delete_owner_files(self, ctx: TenantContext, owner: OwnerRef) -> int:
        """Tombstone every file of an owner being deleted (pinned ones too); returns how many."""
        # Kinds: session, api_key, run. Callers: oaf-api (M6, M8), oaf-orchestrator.
    async def set_owner_expiry(self, ctx: TenantContext, owner: OwnerRef, expires_at: datetime | None) -> int:
        """Set the retention expiry of an owner's unpinned files (M9 at run end and on a retention change)."""
        # Kinds: run, session, api_key. Callers: oaf-orchestrator.
    async def sweep_tenant(self, ctx: TenantContext) -> SweepReport:
        """One tenant's sweep: tombstone expired unpinned files, delete bytes and keys past the grace, reconcile orphans."""
        # Kinds: job only. Callers: oaf-orchestrator (the sweep-job worker, ADR 0006 rule 9).
```

### Internal operations (amended 2026-11-18, oaf-kernel#181)

`oaf-runner` stores a paused long-lived run's workspace snapshot as a file of the run and reads it
back at resume (M10 section 2 *Workspace*). It is a separate process, so it reaches M18 through the
internal listener. `FilesInternalV1` (`/internal/m18/v1/…`) declares the three operations it needs:

```python
class CreateRunFile(BaseModel):                # extra fields refused; no owner field
    name: str                                  # 1-255
    content_type: str                          # 1-255
    size: int                                  # >= 0: the exact bytes the upload carries

class RunFileCreated(BaseModel):
    file: FileMeta                             # pending, owner the caller's run, no expiry of its own
    upload: Link                               # PUT, max_size = size

@contract(module="m18", major=1)               # /internal/m18/v1/<operation>
class FilesInternalV1(Protocol):
    async def create_run_file(self, request: CreateRunFile) -> RunFileCreated: ...
    async def get_file(self, request: GetFile) -> FileMeta: ...                   # GetFile(file_id)
    async def issue_download_link(self, request: IssueDownloadLink) -> Link: ...  # IssueDownloadLink(file_id)
```

| Operation | Callers | Kinds | Idempotency key | Returns a secret | Errors |
|---|---|---|---|---|---|
| `create_run_file` | `runner` | `run` | no | yes | `file.owner_not_found`, `file.too_large` |
| `get_file` | `runner` | `run` | no | no | `file.not_found` |
| `issue_download_link` | `runner` | `run` | no | yes | `file.not_found`, `file.not_uploaded` |

1. **The caller's own run only.** The run is the credential's (the `run` credential's actor), never a
   request field. `create_run_file` takes no owner: the file is owned by `OwnerRef(kind="run",
   id=<the caller's run>)`. `get_file` and `issue_download_link` answer `file.not_found` for a file of
   another tenant, of another run of the same tenant, and of any owner that is not a run, including
   one the run's version pins (which rule 7 admits in process). The three cases cannot be told apart.
2. **Bytes go through links, never through the adapter.** The internal adapter carries one JSON body
   each way, and a workspace archive is bounded only by the installation's largest workspace.
   `create_run_file` reserves a `pending` file and answers a `PUT` link with `max_size` = `size`
   (single use, at most 15 minutes; an upload of any other size is `file.too_large` or
   `file.size_mismatch`). `issue_download_link` answers a `GET` link to a `stored` file. The runner
   sends both **from its own process** to section 3's `uploadFileContent` and `downloadFileContent`
   on M18's origin, never from a box and never through the broker or the egress allowlist. Each link
   is bound to the run credential that issued it and dies with it (revoked at run end).
3. **Expiry is the run's.** Nothing sets one: a run-owned file's `expires_at` is null while the run is
   live, then the run's `retain_until`, which M9 pushes with `set_owner_expiry` (oaf-kernel#178).
4. **Both link operations return a secret** (ADR 0020 amendment 7): a link URL carries its 256-bit
   secret, which M18 stores only as its sha256. So they are never deduplicated (an idempotency row
   would store the secret) and neither request nor answer is logged. They are **not mutating**, for
   `M10.proxy_fetch`'s reason: never deduplicated, so a key buys nothing. A repeat reserves a second
   pending file of the run or issues a second link; either expires with the run or within 15 minutes.
5. `api` is not a caller: M18 runs in `oaf-api`, which calls `Files` in process.

**Package objects for a run** (amended 2026-11-19, oaf-kernel#185). A fourth operation serves M10's
`start_box` the archive, signatures and certificates of each package a box mounts:

```python
class GetInstallationObjectForRun(BaseModel):  # extra fields refused; no run field
    package_digest: str                        # sha256:<64 hex>, a package the caller's run pins
    kind: InstallationObjectKind
    identity_digest: str                       # the object's own handle
    offset: int = 0                            # >= 0
    length: int = INSTALLATION_CHUNK_MAX_BYTES # 1 .. 4 MiB

class InstallationObjectChunk(BaseModel):
    size: int                                  # the whole object's
    offset: int
    content_sha256: str                        # 64 hex, the whole object's
    data: Base64Bytes                          # from offset, at most length; empty at or past the end

class FilesInternalV1(Protocol):               # the fourth operation
    async def get_installation_object_for_run(self, request: GetInstallationObjectForRun) -> InstallationObjectChunk: ...
```

| Operation | Callers | Kinds | Idempotency key | Returns a secret | Errors |
|---|---|---|---|---|---|
| `get_installation_object_for_run` | `runner` | `run` | no | no | `installation_object.not_found`, `installation_object.not_pinned`, `file.integrity_failed` |

6. **The authority is the pinned package, not the object.** M9's pins name a package's identity
   digest, which is the archive's handle but not a signature's or a certificate's (those are
   `extension_signature` objects keyed by the sha256 of their bytes, oaf-api#466 ruling 6). So the request
   names both. `installation_object.not_pinned` unless `package_digest` is one of the caller's own run's
   pins (`M09.get_run_pins` under the forwarded credential) **and** the object is that package's: its
   archive (`identity_digest == package_digest`), or one of the package's `signature_objects` or
   `certificate_objects` as M5 recorded them at install, which `oaf-api` reads in process and never takes
   from the request. This check comes first, so a run learns nothing about objects of packages it does not
   pin. `file.integrity_failed` when the stored bytes do not match the content digest recorded at write
   time, for every chunk; `content_sha256` is that recorded digest, never one computed from the bytes
   being read (review round 1).
7. **Bytes in bounded chunks.** An installation object has no file row for a link to point at, so the
   runner reads it by offset, at most 4 MiB a call, until it has `size` bytes, and checks the whole against
   `content_sha256`. The box checks the identity digest and the signatures again (ADR 0002).

### Installation objects

```python
class InstallationObjects(Protocol):
    async def put_installation_object(self, kind: InstallationObjectKind, identity_digest: str, data: AsyncIterator[bytes]) -> InstallationObject:
        """Store signed code by identity digest (extension install on an operator's request, platform upgrades)."""
        # Kinds: none (no tenant credential can write here). Callers: oaf-api (M5 on operator request, M17).
    async def get_installation_object_for_run(self, ctx: TenantContext, kind: InstallationObjectKind, identity_digest: str) -> AsyncIterator[bytes]:
        """Serve an archive to a run only if the run's pinned packages name that digest."""
        # Kinds: run. Callers: oaf-runner (box start).
```

### Maintenance (installation-scoped; M18's maintenance role)

The maintenance role is the login **`oaf_files_maintenance`** of the `oaf-files-maintenance` process
(amended 2026-11-16, oaf-api#406; M01 section 1 *Maintenance logins*), not `oaf_maint`.

```python
class FilesMaintenance(Protocol):
    async def purge_deleted_tenants(self) -> int:
        """Claim each tombstone past its grace, `purge_prefix` its bytes, complete the claim; returns how many."""
        # Kinds: none. Runs as the M18 maintenance role only; no other caller.
    async def sweep_installation(self) -> SweepReport:
        """Remove unreferenced objects under `installation/` only."""
    async def purge_health(self) -> PurgeHealth:
        """Platform health: tombstones past `deleted_at` + grace + 1 day, and failed attempts; counts only."""
        # Kinds: none. Callers: oaf-api (M13).
    async def purge_grace(self) -> timedelta:
        """The grace before tombstoned bytes and keys are deleted; M17's backup window must stay under it."""
        # Kinds: none. Callers: the M17 commands.
    async def backup_objects(self, destination: BackupTarget) -> ObjectBackupReport:
        """Copy every stored object (still encrypted) to the backup destination, after Postgres (6.15)."""
        # Kinds: none; run by M17's `backup` command under the operator-held `oaf_maint` credential.
    async def restore_objects(self, source: BackupTarget) -> ObjectRestoreReport:
        """Restore objects onto a fresh install and reconcile them against the restored rows."""
        # Kinds: none; run by M17's `restore` command under `oaf_maint`.

class TenantIds(Protocol):
    async def is_tenant_id_tombstoned(self, tenant_id: str) -> bool:
        """M2 at tenant creation: refuse an id that has a tombstone (ADR 0006 A6). The argument is a new
        id being checked, never where a call acts."""
        # Kinds: none (through `oaf.tenant_id_tombstoned(uuid)`). Callers: oaf-api (M2), oaf-auth.
```

### Object store (the adapter interface; only M18 holds an adapter)

```python
class ObjectStore(Protocol):
    async def put(self, resolved_tenant: str, key: str, data: AsyncIterator[bytes]) -> None: """Streaming write."""
    async def get(self, resolved_tenant: str, key: str, byte_range: tuple[int, int] | None) -> AsyncIterator[bytes]: """Streaming read, with ranges."""
    async def head(self, resolved_tenant: str, key: str) -> ObjectHead: """Size and existence."""
    async def delete(self, resolved_tenant: str, key: str) -> None: """Delete one object."""
    async def list(self, resolved_tenant: str, prefix: str) -> AsyncIterator[str]: """Keys under a prefix, for the sweeper."""
    async def purge_prefix(self, tenant_id: str) -> int: """Delete-only purge of a deleted tenant; id only from `oaf.claim_tenant_purge()`."""
```

`resolved_tenant` here is the adapter's **second, independent tenant source**, not a caller-chosen
tenant: it is the API-resolved tenant (or, under a job credential, the tenant from the dequeue result).
The adapter refuses unless it equals the database-derived tenant (`oaf.current_tenant()` in the same
transaction) **and** the key starts with `tenants/<that tenant>/`; on local disk it also refuses `..`,
symlinks (`O_NOFOLLOW`) and anything outside the tenant's directory (ADR 0006 rule 4). `purge_prefix`
is the one exception, reachable only from `purge_deleted_tenants`.

### Rules every operation follows (ADR 0006)

1. **Bytes only through a metadata row under RLS**: every read, link and delete starts by loading the
   file's row in the request's transaction; a wrong id is "not found" before any storage call. No
   operation takes an object key from a caller.
2. **Encryption:** each file has its own data key from `M03.create_file_key`; AES-GCM segments, nonce =
   segment number, associated data binds tenant, file, segment number and a final-segment flag.
3. **Write order:** create file key → write encrypted bytes → write the row (for an upload through a
   link, the row write is `oaf.complete_link_upload`, section 3). **Delete:** the row
   becomes a tombstone in the same transaction; bytes and key are deleted only by the sweep after a
   grace longer than the longest backup window (default 24 h).
4. **Sweep reconciliation:** a key or object older than the grace is deleted only if it has **no row
   and no tombstone**.
5. **Retention** (6.10): a file reference stays valid while its owner run is retained or while it is
   pinned; retention deletes unpinned files with their run (via `set_owner_expiry`); the sweeper removes
   anything no longer referenced.
6. **Downloads** carry `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`. **No
   presigned bucket URLs** (A1).
7. **Boxes** reach files only through the API with the run token; they never hold a storage
   credential (ADR 0006, ADR 0014 *Runner*). A run credential may create files only for its own run and
   read files of its own run, of the owners its version pins, and of a child run it awaited (amended
   2026-12-16, OpenAgenticFramework#37). It writes, pins and deletes only its own run's files.

## 3. Public API

| Method | Path | operationId | Request | Response | Errors | Kinds |
|---|---|---|---|---|---|---|
| POST | `/v1/files` | `createFile` | `{owner:{kind,id}, name, content_type, size, write_key?}` | 201 `{file, upload:{url, expires_at}}` | `file.owner_not_found`, `file.owner_kind_invalid`, `file.too_large`, `file.already_uploaded` (only with a `write_key`), `auth.forbidden` | session, api_key, run, delegation |
| PUT | `/v1/files/{file_id}/content` | `uploadFileContent` | bytes; signed link (`link`, `secret`, `sig` query) | `FileMeta` | `file.link_invalid` (also for an expired or unknown link, minor n3), `file.too_large`, `file.size_mismatch`, `file.already_uploaded` | **the signed link** (no bearer credential; redeemed for a `file_link` credential for this file and `PUT` only, R27) |
| GET | `/v1/files/{file_id}` | `getFile` | — | `FileMeta` | `file.not_found` | session, api_key, run, delegation |
| GET | `/v1/files` | `listFiles` | `owner_kind`, `owner_id`, `limit`, `cursor` | `Page[FileMeta]` | `file.owner_not_found`, `request.bad_cursor` | session, api_key, run, delegation |
| POST | `/v1/files/{file_id}/download-link` | `createDownloadLink` | — | `{url, expires_at}` | `file.not_found`, `file.not_uploaded` | session, api_key, run, delegation |
| POST | `/v1/files/{file_id}/upload-link` | `createUploadLink` | — | `{url, expires_at}` | `file.not_found`, `file.already_uploaded` | session, api_key, run, delegation |
| GET | `/v1/files/{file_id}/content` | `downloadFileContent` | signed link (`link`, `secret`, `sig` query); optional `Range` | bytes (`Content-Disposition: attachment`, `nosniff`) | `file.link_invalid` (also for an expired or unknown link, minor n3), `file.range_invalid`, `file.integrity_failed` | **the signed link** (redeemed for a `file_link` credential for this file and `GET` only, R27) |
| POST | `/v1/files/{file_id}/pin` | `pinFile` | — | `FileMeta` | `file.not_found` | session, api_key, delegation |
| DELETE | `/v1/files/{file_id}/pin` | `unpinFile` | — | `FileMeta` | `file.not_found` | session, api_key, delegation |
| DELETE | `/v1/files/{file_id}` | `deleteFile` | — | 204 | `file.not_found` | session, api_key, run (own run's files), delegation |

**Redeeming a signed link** (fix I16; changed in fix round 2, rulings R27, R33; changed by Ruling (2026-10-29) T9). (1) The
signature over (link id, file id, method) is checked with the link-signing key before any database call, as
a cheap first filter; a bad one is `file.link_invalid`. (2) `oaf.redeem_file_link(link_id, secret)` — M18's
own definer, owned by `m18_link_lookup` (`BYPASSRLS`, `SELECT` on `file_links` only), executable by
`oaf_app` — finds the link row and **verifies the link secret first, inside the function**, against
`secret_hash` in constant time, so no code path holding only a link id can redeem it; an unknown link, a
wrong secret and an expired link all answer the **same** `file.link_invalid` (no existence oracle; minor n3,
Task 12 fix round 2). It refuses an expired or mismatched
link. It writes nothing. It calls M1's `oaf.mint_file_link_credential(tenant_id, link_id,
issuing_credential_id, file_id, method, expires_at)` with the **link row's** values; M1 refuses unless the
issuing credential is still live **and belongs to that tenant**, refuses a second credential for a `PUT`
link (**single use**), and mints a **`file_link` credential** in that tenant bound to that link, reaching
**that one file and that one method only**. It returns that credential, file id, method and maximum size,
never a tenant id. (3) **Every later step runs under that `file_link` credential, with RLS**: the request
opens its `scoped_transaction` with it; `files`' policy admits it for that one row only (read for `GET`;
read and update for `PUT`), `outbox`'s for rows about that file only, and no other table admits it;
`authorize` admits only `file.read_content` / `file.write_content` on that file (M01 step 1); M3 unwraps
that file's key through its own `m03_vault.file_key_for_link()`, keyed on the credential's file (M3's
`file_keys` policy does not admit `file_link`). **No role holds a table-wide `UPDATE` for links. The
issuing credential is never adopted**: a link reaches one file and one method, never outlives the
credential that issued it, and dies with it.

**Completing an upload through a link** (fix round 4, ruling on NI3-B; changed by Ruling (2026-10-29) on
m4-6 and Ruling (2026-10-29) T9). An upload turns a reserved file into a stored one: a file key, the file row's update, a
`file.file.stored` outbox row and an audit entry. All of it runs **under the link's own `file_link`
credential, with RLS**: (a) the file key comes from M3 through its contract, `M03.create_file_key`, which
under a `PUT` `file_link` is served only by M3's own `m03_vault.create_file_key_for_link(integer, bytea, bytea)` (the wrapped key M3 made; amended 2026-11-16, oaf-api#382) for the one file
named by `oaf.current_file_link()` (M18 checks its own row is `pending` before it asks; minor m4-5); (b) the
bytes are encrypted and written; (c) **`oaf.complete_link_upload(uuid, bigint, text)`** (link id, size,
digest) — M18's own definer, **owned by M18's table-owner role and subject to `FORCE` row-level security**,
never `BYPASSRLS`, executable by `oaf_app` — refuses unless `oaf.current_credential_kind()` is `file_link`
and `oaf.current_file_link()` names **this link id**, its file and `PUT`, and the file is `pending`; then,
through the `files` and `outbox` policies that admit that credential for that file only, marks the file
`stored` with its size and digest and writes `file.file.stored`, and records the audit entry through M13's
own `m13_observability.record_link_audit(text)` (action only — the file, tenant and actor all come from the
link's credential, T16; executable only by the owner of
`oaf.complete_link_upload`; the tenant is `oaf.current_tenant()` under the link's credential, never an
argument). **The entry's actor is the issuing credential's actor, with audit source `file_link`** (Ruling
(2026-10-29) on m4-6): M1 copied that actor onto the `file_link` credential at mint, and `record_link_audit`
reads it through `oaf.current_file_link()` — no caller passes it (Ruling (2026-10-29) T14). Redemption, key creation, the byte upload
and completion may be **separate transactions** while the credential is live (at most the link's
15-minute expiry); no transaction is held open across the upload.

## 4. Events

### Emitted

Module events in `m18_files.outbox`, read through the ADR 0015 pattern (ruling R10). No payload carries
a key, a link or file content.

| Type | Payload |
|---|---|
| `file.file.stored` | `file_id`, `owner`, `size`, `content_type` |
| `file.file.pinned` / `file.file.unpinned` | `file_id`, `by` |
| `file.file.deleted` | `file_id`, `owner`, `reason` (`requested`, `owner_deleted`, `retention`) |
| `file.file.purged` | `file_id` (bytes and key gone) |
| `file.tenant.purged` | `tenant_tombstone_id` (the tenant no longer exists) |
| `file.tenant_purge.stalled` | `attempts`, `last_error` — **installation stream** (no tenant); M13 consumes it and raises the platform-health alert (m6: M18's maintenance has no credential, so it emits the fact instead of calling `M13.raise_alert`) |

### Consumed

None. Tenant deletion reaches M18 through `oaf.enqueue_tenant_purge()` in M2's deletion transaction
(ADR 0006 rule 10), not as an event; run retention through `set_owner_expiry` called by M9.

## 5. Errors

| Code | HTTP | en | es |
|---|---|---|---|
| `file.not_found` | 404 | File not found. | No se encontró el archivo. |
| `file.owner_not_found` | 404 | The run, agent or workflow this file belongs to was not found. | No se encontró la ejecución, el agente o el flujo al que pertenece este archivo. |
| `file.owner_kind_invalid` | 400 | Files cannot belong to that kind of object. | Los archivos no pueden pertenecer a ese tipo de objeto. |
| `file.too_large` | 413 | The file is larger than allowed. | El archivo es más grande de lo permitido. |
| `file.size_mismatch` | 400 | The uploaded size does not match the declared size. | El tamaño subido no coincide con el declarado. |
| `file.link_invalid` | 403 | This file link is not valid. | Este enlace de archivo no es válido. |
| `file.not_uploaded` | 409 | This file has not finished uploading. | Este archivo no terminó de subirse. |
| `file.already_uploaded` | 409 | This file has already been uploaded. | Este archivo ya se subió. |
| `file.range_invalid` | 416 | The requested byte range is not valid. | El rango de bytes pedido no es válido. |
| `file.integrity_failed` | 500 | The file could not be read intact. | No se pudo leer el archivo íntegro. |
| `file.storage_unavailable` | 503 | File storage is not available right now. | El almacenamiento de archivos no está disponible en este momento. |
| `file.storage_refused` | 500 | File storage refused the request. | El almacenamiento de archivos rechazó la solicitud. |
| `installation_object.not_found` | 404 | Package archive not found. | No se encontró el archivo del paquete. |
| `installation_object.not_pinned` | 403 | This run does not use that package. | Esta ejecución no usa ese paquete. |

`file.storage_refused` is the adapter's wall refusal (tenants disagree, wrong prefix, path escape). It
is logged and alerted as a defect; the caller sees only the generic message. Kernel codes also
returned: `auth.unauthenticated`, `auth.forbidden`, `request.validation`, `request.bad_id`,
`request.bad_cursor`.

## 6. The fake

`FakeFiles` and `FakeObjectStore` in `oaf_kernel.fakes.m18`:

- Metadata and bytes in memory, partitioned by tenant; a file of another tenant is `file.not_found`.
- Links are real signed tokens with a fake clock (`fake.advance(seconds)`), so expiry, method and
  tenant binding behave as in the real one.
- Delete tombstones; `fake.advance` past the grace plus `sweep_tenant` removes bytes, and records the
  `M03.delete_file_key` calls it would make. `set_owner_expiry` and pinning behave as specified.
- `FakeObjectStore` enforces rule 4 exactly (tenant agreement, prefix, `..`, symlinks), so the shared
  suite can prove its refusals.
- **Error injection:** `fake.fail_next(operation_name, code)` for any code in section 5;
  `fake.corrupt(file_id)` makes the next read raise `file.integrity_failed`;
  `fake.storage_down()` makes every storage call raise `file.storage_unavailable`.
- **Internal operations** (amended 2026-11-18, oaf-kernel#181): `FakeFilesInternal` serves
  `FilesInternalV1` over a `FakeFiles`, reading the credential bound to the call as a handler behind
  the internal listener does. It refuses any kind but `run` (`auth.credential_kind_not_accepted`) and
  answers `file.not_found` for every file not owned by the caller's run.
- **`write_key`** (amended 2026-11-28, OpenAgenticFramework#655): real in the fake, with every rule of that amendment.

## 7. Contract tests

One suite runs against the fake, the local-disk adapter and the S3-compatible adapter (ADR 0006 rule 12),
and through the in-process and HTTP implementations (ADR 0020).

- `test_link_for_another_tenants_file_refused`
- `test_wrong_file_id_not_found_before_storage_call`
- `test_adapter_refuses_when_tenants_disagree`
- `test_adapter_refuses_key_outside_tenant_prefix`
- `test_local_disk_refuses_dotdot_and_symlinks`
- `test_no_operation_takes_object_key_from_caller`
- `test_object_encrypted_with_per_file_key`
- `test_segment_moved_reordered_or_truncated_fails_to_decrypt`
- `test_other_tenants_ciphertext_does_not_decrypt`
- `test_link_expires_at_its_time`
- `test_link_bound_to_file_method_and_tenant`
- `test_upload_link_enforces_max_size`
- `test_download_is_attachment_with_nosniff`
- `test_no_presigned_bucket_url_is_ever_issued`
- `test_run_credential_files_only_for_own_run`
- `test_delete_tombstones_and_bytes_survive_grace`
- `test_sweep_deletes_bytes_and_key_after_grace`
- `test_sweep_keeps_key_or_object_with_row_or_tombstone`
- `test_sweep_removes_orphan_key_and_object`
- `test_retention_deletes_unpinned_files_with_run`
- `test_pinned_file_survives_retention`
- `test_sweep_runs_under_job_credential_only`
- `test_job_credential_refused_by_tables_that_do_not_admit_it` (ruling R6 widens ADR 0006 A2: each module names the tables its jobs need)
- `test_installation_object_served_only_to_pinning_run`
- `test_tenant_credential_cannot_write_installation_scope`
- `test_tenant_purge_only_after_grace_and_without_tenant_row`
- `test_tenant_purge_never_touches_installation_prefix`
- `test_failed_purge_records_error_and_alerts_after_grace_plus_one_day`
- `test_tombstoned_tenant_id_refused_at_creation` (with M2)
- `test_restore_drill_every_file_restores_and_decrypts` (with M17)
- `test_purge_health_has_no_tenant_data`
- `test_backup_objects_then_restore_objects_round_trip` (with M17)
- `test_intake_job_credential_may_store_attachment_for_its_trigger` (R6)
- `test_owner_kinds_for_templates_exports_and_packages_are_accepted`
- `test_unknown_owner_kind_refused_with_owner_kind_invalid` (m5)
- `test_upload_of_wrong_size_refused_with_size_mismatch` (m5)
- `test_link_dies_when_issuing_credential_is_revoked` (fix I16)
- `test_link_redemption_grants_one_file_and_method_and_returns_no_tenant` (fix I16, R27) — the `file_link` credential is refused on every other file, method and operation.
- `test_link_redemption_needs_the_link_secret_inside_the_definer` (R27) — a correct link id with a wrong or missing secret is `file.link_invalid`, whatever the caller checked first.
- `test_link_lifetime_capped_at_15_minutes` (R27, minor m-9)
- `test_redeem_definer_has_no_grant_outside_m18_files` (R33) — it reads no `oaf.credentials` row itself.
- `test_file_link_credential_refused_by_rls_on_every_other_table_and_row` (fix round 3) — only its one `files` row is visible.
- `test_file_link_mint_refuses_issuer_of_another_tenant` (fix round 3)
- `test_issuing_credential_id_comes_from_the_credential_in_scope` (fix round 3)
- `test_upload_link_stores_file_emits_stored_event_and_audits` (fix round 4)
- `test_link_lookup_role_has_select_on_file_links_only` (Ruling (2026-10-29) T9) — the guard checks `m18_link_lookup`'s grants: no `UPDATE`, no other table.
- `test_file_link_admitted_only_for_its_file_row_and_its_outbox_rows` (Ruling (2026-10-29) T9) — under the link's credential, updating another `files` row or inserting an outbox row about another file affects 0 rows / is refused.
- `test_put_link_redeemed_once` (Ruling (2026-10-29) T9) — a second redemption of an upload link is refused by M1's mint.
- `test_complete_link_upload_accepts_only_the_links_own_credential_across_transactions` (fix round 5, NI4-B) — redeem, upload and complete in separate transactions succeed while the link credential is live; another credential (another link's `file_link`, a session, an expired or revoked link credential) is refused.
- `test_link_id_is_random_uuid` (fix round 5)
- `test_put_file_link_writes_only_its_file_row_and_its_outbox_rows_and_no_audit_directly` (fix round 4; Ruling (2026-10-29) T9)
- `test_run_file_visible_only_to_who_may_see_the_run` (fix I17, through `M09.get_run`)
- `test_stalled_purge_emits_installation_event` (m6)
- `test_job_credential_admitted_only_on_listed_tables`
- `test_a_write_key_reserves_the_same_file_again` (amended 2026-11-28, OpenAgenticFramework#655) — one row, the same id, a fresh link that stores the bytes; concurrent first reserves too.
- `test_a_repeated_reserve_supersedes_the_earlier_link` (amended 2026-11-28, OpenAgenticFramework#655) — the earlier link stores nothing afterwards, whether it was unused or had claimed the file; the newest link's upload is stored.
- `test_a_stored_write_key_is_already_uploaded_with_its_file_id` (amended 2026-11-28, OpenAgenticFramework#655)
- `test_a_write_key_with_another_name_type_or_size_is_refused` (amended 2026-11-28, OpenAgenticFramework#655) — pending and stored; the row is unchanged.
- `test_a_write_key_is_its_owners_and_free_after_a_delete` (amended 2026-11-28, OpenAgenticFramework#655)
- `test_a_write_key_is_for_a_run_credential_only` (amended 2026-11-28, OpenAgenticFramework#655)

Internal operations (phase 3; amended 2026-11-18, oaf-kernel#181), run through the internal listener
as service `runner`:

- `test_runner_stores_and_reads_back_a_file_of_its_own_run`
- `test_runner_file_of_another_tenant_is_not_found`
- `test_runner_file_of_another_run_is_not_found`
- `test_runner_file_owner_comes_from_the_credential`
- `test_runner_file_expires_with_its_run`
- `test_runner_links_die_with_the_run_credential`
- `test_runner_upload_takes_exactly_the_declared_size`
- `test_runner_upload_link_is_redeemed_once` — a second `PUT` of the upload link is refused at redemption (T9), also after a first attempt that failed, and the stored bytes stay as they were
- `test_runner_files_admit_only_a_run_credential`

**Package objects for a run** (amended 2026-11-19, oaf-kernel#185), suite `M18PackageObjectsSuite`:

- `test_runner_reads_a_pinned_package_archive_in_chunks`
- `test_runner_reads_the_signatures_and_certificates_of_a_pinned_package`
- `test_runner_package_object_not_pinned_by_its_run_is_refused`
- `test_runner_package_object_pinned_in_another_tenant_is_refused`
- `test_runner_object_of_another_package_is_refused`
- `test_runner_package_objects_admit_only_a_run_credential`
- `test_runner_corrupted_package_object_is_integrity_failed` — the harness changes one stored byte behind the recorded digest; every chunk is refused, and the untouched signature is still served

## 8. Phase

| Phase | Delivers |
|---|---|
| 2 | Fake and `FakeObjectStore` first. Both adapters; tenant and installation scopes; streaming encryption with M3 file keys; signed links through M18; pinning; delete with owner; retention through `set_owner_expiry`; tombstones; live-tenant sweep jobs under the `job` credential; the maintenance role's tenant purge and installation sweep; artifacts uploaded by boxes |
| 3 | Knowledge source files (owner agent, ADR 0005); workspace snapshots of paused long-lived runs; extension archives and signatures by identity in installation scope (ADR 0002) |
| 4 | Workflow outputs over 10 MB by reference; inbound-email attachments |
| 5 | Delegation credentials on installation-owned files; bundle assets if M14 stores them here |

## Handed to

- **The wrapped file keys, the four file-key operations, installation keys and secrets, and
  `oaf.read_installation_secret`**: M3 (ADR 0006 rules 5, 7; A4).
- **Writing the tenant tombstone, removing queued jobs and credentials, and refusing tombstoned ids at
  tenant creation**: M2 (ADR 0006 rule 10, A6).
- **Scheduling `oaf.enqueue_sweep_jobs()` and dequeuing sweep jobs**: M9 (ADR 0006 Modules).
- **Object backups with the backup command, the recorded backup window, the restore drill**: M17
  (ADR 0006 rule 9 and Modules).
- **The `job` credential kind and the purge definers**: M1's `oaf` schema, under ADR 0014's guard
  (A2, A3).
- **Who may install extensions**: M14 and M2 (ADR 0006 *What this does not settle*).

## Open questions

1. **Link signing key** (owner: M18 with M3, phase 2): ADR 0006 says links are "signed by the platform"
   but not with which key or where it lives; this contract assumes an installation secret in M3, read
   through `M03.read_installation_secret`, and created at first boot by M17. **Resolved 2026-11-03
   (P2-G13):** the installation secret `m18_link_signing_key`, created by `oaf-admin first-boot`
   (idempotent, so an upgraded install gets it on its next start) and read through
   `M03.read_installation_secret`. Rotating it invalidates links for at most their 15 minutes.
2. **Visibility of a pinned artifact after its run expires:** the permission check is "the caller can
   see the owning run"; once the run is deleted that check has no owner. **Resolved 2026-11-03
   (P2-G14):** the check falls to admin and above.
3. **Summary-only runs and artifacts:** 6.10 says such runs keep no inputs, outputs or item data; it
   does not say whether their artifacts are kept. **Resolved 2026-11-03 (P2-G15):** they are stored for
   the run's life, expire at run end and cannot be pinned (`run.data_not_kept`).
5. **Segment size, key-cache rules and per-file unwrap cost; quotas per tenant; the exact grace period**
   (ADR 0006 *What this does not settle*): phase 2, with M3 and M9. **Resolved 2026-11-03 (P2-G27):**
   64 KiB segments, a 60 s key cache, no per-tenant quota in phase 2, grace 24 h; phase 2 Task 1
   measures the per-file unwrap cost. Segment size is fixed per file once written.
6. **Whether DigitalOcean Spaces keys can be limited to one bucket** (defence in depth): not verified.
7. **M18's bandwidth and timeouts**: every byte passes through M18 (no presigned URLs); its scaling is
   not measured. **Resolved 2026-11-03 (P2-G28):** measured in phase 2 Task 1 and recorded; no limit is
   set.

Owners: 6 — M18 with the glue repository (1, 2, 3, 5 and 7 resolved at phase 2 start).

**Resolved in fix round 1 (2026-10-29):** signed links with no credential (redeemed through
`oaf.redeem_file_link`; since fix round 2, ruling R27, for a one-file, one-method `file_link` credential,
with the link secret verified inside the definer and a 15-minute maximum); the run `Target` built from `M09.get_run`; owner
kinds and error columns aligned; the stalled-purge alert is an installation event M13 consumes.

**Resolved in the cross-check (2026-10-29):** storing files with no credential (was OQ 4) — ruling R6,
the intake is a job and stores attachments under its `job` credential (an amendment to ADR 0006 A2's
"sweeps only"); non-run event transport (was OQ 8) — ruling R10.

## Amendments

Listed for Task 12 in [`README.md`](README.md) *Amendments for Task 12* (ruling R17):

- **A:** A28 (`oaf.tenant_id_tombstoned(uuid)`), A84 (`oaf.redeem_file_link(uuid, text)`, M18's own since
  fix round 2), A93 (`oaf.mint_file_link_credential`, M1's, called by A84), A98
  (`oaf.current_credential_id()`, `oaf.current_file_link()`), A102 (`oaf.complete_link_upload`, fix round 4),
  A76 (M18's own
  `read_outbox`, R38); the ADR 0006 A3
  definers it already relies on (`oaf.enqueue_sweep_jobs()`, `oaf.claim_tenant_purge()`,
  `oaf.complete_tenant_purge(uuid)`) are pending from ADR 0006.
- **B:** none new (M18's entry is pending from ADR 0006 A5).
- **C:** C5 (tables admitting `job`: `files`, `outbox`), C47 (signed links bound to the issuing
  credential), C53 (per-module event readers, R38), C56 (the `file_link` credential, R27, which replaces
  C47's adoption); fix round 3: C68 (`file_link` confined by `files`' policy), C72 (the link upload path).

## Phase 2 amendments (2026-11-03, Task 0h)

Written by OpenAgenticFramework#70 before the phase 2 kernel tasks; each ruling's wording is in
[`../rulings.md`](../rulings.md) *Phase 2 start*.

1. OQ 1 (link-signing key, P2-G13), OQ 2 (pinned artifact after its run, P2-G14), OQ 3 (summary-only
   artifacts, P2-G15), OQ 5 (segments, key cache, quotas, grace, P2-G27) and OQ 7 (bandwidth, P2-G28)
   resolved.

## Amendments (2026-11-16, oaf-api#404 and oaf-api#406)

(Item 1's residual was removed the same day by oaf-api#405; see *Amendments (2026-11-16, oaf-api#405)*.)

1. **What a `file_link` reaches outside M18** (section 1): nothing, by a clause on every other tenant
   wall, apart from the stated residual on M3's key tables under a `PUT` link until oaf-api#405 (M03
   *Amendments (2026-11-16, oaf-api#404)*). Ruling on oaf-api#404.
2. **M18's maintenance role is `oaf_files_maintenance`** (section 2 *Maintenance*), which replaces
   `oaf_maint` on `oaf.claim_tenant_purge()`, `oaf.complete_tenant_purge(uuid)` and
   `m18_files.purge_health`, with `SELECT (id, kind)` on `installation_objects` for the installation
   sweep (oaf-api#406, after oaf-api#398). Coordinator ruling on OpenAgenticFramework#71.

## Amendments (2026-11-16, oaf-api#405)

1. **No residual** (section 1): M3's key tables refuse every link like every other wall outside M18; the
   upload's key read and count go through M3's A168 (M03 *Amendments (2026-11-16, oaf-api#405)*).

## Amendments (2026-11-18, oaf-kernel#181)

M10's workspace snapshot (oaf-kernel#175) has `oaf-runner` call M18 under the run's credential, but
M18 declared no internal operation, so no separate process could.

1. **`FilesInternalV1`** (section 2 *Internal operations*): `create_run_file`, `get_file` and
   `issue_download_link`, for caller `runner` and kind `run`, reaching files of the caller's own run
   only.
2. **The bytes cross by link**: the runner `PUT`s the upload link and `GET`s the download link on
   M18's own content routes (section 3) from its own process. No streamed body is added to the
   internal adapter.
3. **Section 6**: the fake serves the declaration (`FakeFilesInternal` over `FakeFiles`), reading the
   bound credential as a mounted handler does. **Section 7** gains nine names, carried by their own
   suite so a harness of the existing names needs no new step.

## Amendments (2026-11-19, oaf-kernel#185)

M10's `start_box` reads each mounted package's objects from M18 under the run's credential, but
`FilesInternalV1` declared no such read, and the in-process `get_installation_object_for_run` checks the
run's pins by digest, which a signature's or certificate's own digest is not.

1. **`FilesInternalV1.get_installation_object_for_run`** (section 2 *Package objects for a run*): caller
   `runner`, kind `run`, not mutating, one bounded chunk per call. The request names the pinned package
   and the object; the object must be that package's.
2. **Section 6**: `FakeFilesInternal` serves it over `FakeFiles`'s run pins and a record of each
   package's signature and certificate handles (`add_package_objects`), checking every read against the
   digest recorded at write (`corrupt_installation_object` plants a mismatch). **Section 7** gains seven
   names in their own suite, so a harness of the existing names needs no new step.

## Amendments (2026-11-28, OpenAgenticFramework#655)

A workflow step whose box stopped during a file save could not be made again safely: nothing tied a file
row to the write that made it, so a repeat made a second file.

**One key, one file.** `createFile` (`create_file`) takes an optional `write_key` of 1 to 200 characters,
from a `run` credential only (`request.validation` otherwise). The executor sends M9's ledger key (M09
*Amendments (2026-11-28, OpenAgenticFramework#655)*). For the owner named, with such a key:

1. **No row holds it** (a tombstoned row does not hold one): an ordinary reserve, with the key on the row.
   Two first reserves at once make one row.
2. **A row holds it under another name, content type or size:** `request.validation`, and the row is
   unchanged. Metadata is never replaced, so stored bytes are always what their row says.
3. **A `pending` row holds it:** that row is reserved again: the same file id and a fresh upload link,
   and **the fresh link supersedes every earlier one**. In one transaction, under the row's lock, the new
   link becomes the file's claiming link (`upload_link_id`) and the write salt is cleared. An earlier link
   cannot claim the file any more, and an upload already under way cannot complete, because it completes
   only while the row carries the salt it claimed with; its object is an orphan, for the sweep.
4. **A `stored` row holds it:** `file.already_uploaded` (409) with `details.file_id`, and no link.

The key is metadata, never a secret and never part of an object key. `create_run_file` (section 2
*Internal operations*) takes none: a snapshot is not a ledgered write.

## Amendments (2026-12-16, OpenAgenticFramework#37)

A workflow's agent node starts an awaited child run per item, and the child's answer, when too large for
an event, or its artifact is a file of the child. A box step after the node runs under the workflow run's
credential, and rule 7 let a run read only its own run's files, so the step was refused.

**A run reads the files of a child run it awaited.** Rule 7 gains one owner: a run whose parent is the
caller's run and which that run awaited (M09 `Run.parent_run_id` and `Run.awaited`), as M9 answers
`get_run` under the caller's credential (M09 section 3 `getRun`: a run reads its own awaited children).
It covers reads only: `getFile`, `listFiles`, `createDownloadLink` and `open_file`. Creating, upload
links, pinning, deleting and retention stay on the caller's own run's files. Not covered, each
`file.not_found` (or `file.owner_not_found` for a listing): a child the run did not await, a grandchild,
another run's child, any run of another tenant (the wall, rule 1). A child reads nothing of its parent's.

**The internal listener is unchanged.** `get_file` and `issue_download_link` in section 2 *Internal
operations* stay on the caller's own run (their rule 1), so a child's files are read through the public
API with the run token, never through the listener.

M01 needs no new rule: a `run` credential's `own_run` scope already admits a run target whose
`Target.parents` names the caller's run (M01 *How `authorize` decides*, step 1), and M18 decides the
child itself, from M9's answer.


## Amendments (2026-12-23, oaf-box#16)

A person uploads a file for an agent (owner kind `agent`) and starts a run of it with the file in the
input, as a `FileRef` (`{"$file": ...}`). Rule 7 gives the run only its own run's files, so the run's
tools were refused (`file.not_found`) and the agent answered with nothing. Measured on the hosted
install on v2026.12.35 with `files.read_text`.

**A person's start hands the files of its input to the run.** A new internal operation,
`grant_run_files` (`GrantRunFiles {run_id, file_ids}` answered `RunFilesGranted`), for caller
`orchestrator` under a `session` or `api_key` credential only. M9 calls it when a person starts an
agent or a workflow run whose input names files, before the run's row exists. M18 admits each file
only if that credential may read it now (`getFile` under it) and it is `stored`: `file.not_found` for
any other (another tenant's, one it cannot see, a deleted one, none at all), `file.not_uploaded` for a
pending one, and then nothing is granted (all or none). At most `MAX_GRANTED_RUN_FILES` (20) files. A
repeat grants nothing new, so the operation is not deduplicated.

**What the grant gives.** The internal `get_file` and `issue_download_link`, and the public `getFile`
and `createDownloadLink` under the run's credential, answer that run for those files as for its own.
Nothing else changes: the file keeps its owner and expiry, no other run gains it, and creating, upload
links, pinning, deleting and retention stay on the run's own files. Rows live in
`m18_files.run_file_grants`, behind the `file_links` wall, and go with their file (`ON DELETE
CASCADE`), so the tenant purge empties them unchanged.

**Who cannot grant.** A `run`, a `job` or a `delegation` credential. So a trigger's start (a webhook
body, an email) and an assistant's test run hand nothing, even when the input names a file of the
tenant: no person checked it. A workflow's agent node does not pass the workflow run's grants on to
its child runs. (The `run` credential and the agent node were changed by *Amendments (2026-12-23,
oaf-orchestrator#40)*.)

## Amendments (2026-12-23, oaf-orchestrator#40)

A workflow started with a file could read it in its own tool steps, but an agent step could not: the
agent runs as a child run, which had no grant, so `files.read_text` answered `file.not_found`.

**A run may hand on a file it may read.** `grant_run_files` now also admits a `run` credential, for
caller `orchestrator` as before. Each file must be one that run may read itself: its own, one of a
child it awaited, or one handed to it. Any other is `file.not_found`, and all or none still holds. A
`job` or a `delegation` credential still cannot grant.

**A workflow run hands its children the files their input names.** M9 calls the operation under the
parent run's credential before the child's row exists, for every child a workflow run starts. A file
the parent may not read, or one still pending, is left out and the child starts without it. Any other
refusal fails the step. Only the first `MAX_GRANTED_RUN_FILES` (20) files named are handed.

**What stays refused.** A trigger's start and an assistant's test run still hand nothing, so a file
their input names is one the workflow cannot read and so cannot hand on. An agent that starts another
agent hands no files. A child gets only the files its own input names, never all of its parent's.
