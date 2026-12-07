# ADR 0016 — Vault scheme (M3)

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): ADR 0006 A4
> (installation keys under points 3, 3a and 3b; `vault_state.active_installation_key_version`, Task 8A
> ruling) and the contracts' amendments C31, C34 and C49. See
> [*Amendments (2026-10-29)*](#amendments-2026-10-29) at the end. **Amended 2026-11-01:** the
> installation-scope writes and the scheduled rotation's login (amendment 6).

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31)** — phase 0 spike, 2026-10-29; revised 2026-10-29 (fix round 1: destroy condition, cross-host
activation, deletion bounds per deployment, filter storage, key on disk); revised 2026-10-29 (fix
round 3: singleton `vault_state` row for the wrap/activation locks, measured). Evidence: the `vault` spike, output in
its `outputs/` — in the maintainers' private notes, not published.

## Question

How are stored secrets encrypted so that each tenant has its own key, the master key can be rotated
with the platform running, and deleting a tenant destroys its key — on a self-hosted install with a
local master key and on the hosted version with a key-management service (KMS)?

Context from the design (6.3): secrets are write-only from the UI and API; each tenant's secrets are
encrypted with that tenant's key, itself encrypted by a master key; the setup screen creates the master
key and asks the operator to back it up; **no backup, no recovery**; no secret in a log, run output,
prompt or error; logs mask any known secret value that slips through. The credential broker (6.3)
decides how a secret reaches a run; this ADR decides only how it is stored.

## Must satisfy

From design section 12, verbatim:

> Per-tenant keys under a master key; rotation without downtime; tenant deletion destroys its key

Measured as (task 9 brief): rotating the master key re-wraps tenant keys **while reads continue** (no
failed read during rotation); deleting a tenant key makes its secrets unreadable; no plaintext secret
in logs (grep the spike's logs for a planted value).

## Options considered

| Option | Per-tenant key | Deletion destroys key | Self-hosted, non-expert | Verdict |
|---|---|---|---|---|
| **A. Envelope encryption:** per-tenant AES-256-GCM data key, wrapped by a master key held in a local file or a KMS | yes | yes (delete the wrapped key) | one file to back up | **measured; chosen** |
| B. One platform key encrypts every secret directly | no | no — a tenant's ciphertext stays readable as long as the platform key lives | simplest | fails the clause; not built |
| C. One KMS key per tenant | yes | yes (KMS scheduled deletion, 7–30 days) | no KMS on a self-hosted box | hosted-only, a KMS call per read unless cached, a per-key monthly charge per tenant; not measured |
| D. External secret store (an OpenBao/Vault-style transit engine) | yes | yes | another stateful service to run, unseal and back up | too heavy for `docker compose up` by a non-expert; not measured |
| E. Encrypt in SQL (`pgcrypto`) | possible | possible | yes | the key travels inside SQL text, where statement logging and `pg_stat_statements` can keep it; not measured |

A was tried first and passed every clause, so later candidates were not built (task 9: stop at the
first that passes).

## Measurements

Where it ran: **a 16-core test machine** (16 cores, 31 GB). Postgres 16 (`postgres:16-alpine`) in a throwaway
container `oaf-spike-va-postgres`, bound to `127.0.0.1` on a random port; the spike ran on the same
host with Python 3.12, `cryptography` and `psycopg`. Postgres rather than SQLite because readers have
to be separate processes on separate connections while the rotation commits row by row, and the
property relied on — a reader's single statement sees a committed key row and its secret together —
is Postgres's MVCC, which is what the platform runs. SQLite in WAL mode would also let readers run
beside the writer, but it would have measured a different database's isolation. The box was shared with other spikes during every run (load average 9–12, I/O pressure
"full" ~20 %), so **times and latencies below are indicative only; the counts are the measurement.**

Setup per run: 3,000 tenants x 3 secrets; 8 reader processes reading random secrets in a loop, each
loading the master key from disk (or the stand-in KMS) on **every** read, no cache; 1 writer process
creating a tenant plus a secret every 10 ms throughout. Rotation: master key re-wrapped one tenant-key
row per transaction (one `UPDATE` of `master_key_id` and `wrapped_dek` together); old master key
destroyed only when no row references it; then 300 tenants get a new tenant key, each secret
re-encrypted in its own transaction, the old key version dropped under a foreign key that refuses the
drop while a secret still uses it.

### Clause 1 — rotation without downtime (`outputs/local-none.txt`, `outputs/kms-none.txt`)

```
== vault spike  provider=local  control=none  tenants=3000x3 readers=8
seeded 3000 tenants / 9000 secrets under mk-521d91b73b49 in 60.5s

[1] rotation while reading
  master rotation mk-521d91b73b49 -> mk-37d8ef36e09d: 3119 tenant keys re-wrapped in 20.58s; rows still on old key after: 0
  tenant-key rotation: 300 tenants, 900 secrets re-encrypted in 9.13s; secrets still on v1 after: 0
  reads total 870305  baseline 76413  during master rotation 525382  during tenant-key rotation 230473
  master key seen by reads during master rotation: {'mk-521d91b73b49': 276950, 'mk-37d8ef36e09d': 248432}
  failed reads: during master rotation 0  during tenant-key rotation 0  whole run 0  
  read latency ms p50/p99: baseline 0.28/0.64  during master rotation 0.28/1.16
  writer (new tenant + secret every 10ms, whole run): ok 1329 failed 0 {}
```

```
== vault spike  provider=kms  control=none  tenants=3000x3 readers=8
seeded 3000 tenants / 9000 secrets under kms-1557a4cf9592 in 55.1s

[1] rotation while reading
  master rotation kms-1557a4cf9592 -> kms-8f3ba06fd38f: 3147 tenant keys re-wrapped in 18.14s; rows still on old key after: 0
  tenant-key rotation: 300 tenants, 900 secrets re-encrypted in 8.98s; secrets still on v1 after: 0
  reads total 807297  baseline 77478  during master rotation 464978  during tenant-key rotation 228966
  master key seen by reads during master rotation: {'kms-1557a4cf9592': 230762, 'kms-8f3ba06fd38f': 234216}
  failed reads: during master rotation 0  during tenant-key rotation 0  whole run 0  
  read latency ms p50/p99: baseline 0.28/0.66  during master rotation 0.28/1.14
  writer (new tenant + secret every 10ms, whole run): ok 1287 failed 0 {}
```

Reads during the master rotation saw **both** master keys roughly half and half, so readers were
genuinely crossing the rotation, not finishing before or starting after it.

### Associated data — a ciphertext cannot be moved between rows

```
[AAD] ciphertext swapped between rows
  same tenant, t02999 s1 ciphertext in s2's row: refused: secret failed authentication
  across tenants, t02998 key+ciphertext in t02997's rows: refused: tenant key failed authentication
```

The first line copies one secret's ciphertext over another secret of the same tenant (same data key);
the second copies tenant A's key row and secrets into tenant B's rows. Without associated data the
first is undetectable by the cipher, because both rows share a key. A ciphertext copied between
tenants *without* its key row fails in any case, since the data keys differ.

### Clause 2 — tenant deletion destroys its key

```
[2] tenant deletion
  deleted 50 tenants; captured ciphertexts 150; wrapped keys left in the live database 0
  captured ciphertexts readable with everything the live system holds: 0/150
  other tenants still readable: 200/200
  LIMIT: pre-deletion database backup + current master key: 150/150 readable
  after the next master rotation destroys the master key that wrapped that backup: 0/150 readable
```

The 150 ciphertexts were captured before deletion, standing in for a replica, a dump or a backup of
the `secrets` table. What the 0/150 shows is that **no wrapped key for those tenants remains in the live
system** (0 rows), so nothing it holds can open them; the count means something because the
`soft-delete` control, which keeps the key rows, reads 150/150 of the same captures. The "LIMIT" lines
are the crypto-shredding limit, discussed under Decision (points 6 and 6a). The spike destroyed the old
master key as soon as no row used it — that is, it measured the case **R = 0**; the destroy condition the
product uses is the stricter one in point 3a.

### Lock pairing for activation (`locking.py`, `outputs/locking.txt`)

Two worker sessions on Postgres 16.15, each set to READ COMMITTED explicitly, on the same test machine in a
throwaway `oaf-spike-va-postgres` container started with `track_commit_timestamp=on`; the first session
holds its lock 600 ms, the second starts 150 ms in, and a third polls `pg_stat_activity` and
`pg_blocking_pids` while the second runs. Ten rounds per case; the first round printed in full.

A round counts as **forced** only if the second session was seen in a `Lock` wait blocked by the first
**and** waited at least 300 ms (HOLD/2); a singleton round that is not forced fails the run, so the ten
rounds are ten observed interleavings, not one interleaving and nine sequential runs. A run with the
second session started after the first commits shows 0 violations and fails on exactly this gate.

"Violation" is decided from the database: each wrap records its key id and transaction id in its own
transaction, the activation records old key, new key and transaction id in its own, and after the round
`pg_xact_commit_timestamp` gives the commit order. A wrap is a violation if it got no key or its key is
not the one active when it committed. The client-side timestamps are a cross-check only; a
disagreement fails the run. Activation also asserts that the `active_key_id` it locked is the expected
old key.

```
server: 16.15  track_commit_timestamp: on

== singleton
  case 1 (wrap holds lock, activation arrives)
    round 1: activation session while the other holds its lock: Lock/transactionid, blocked by the first session
    round 1: wrap waited 2 ms, activation waited 457 ms
    round 1 (database): wrap row key mk-a; activation mk-a->mk-b committed AFTER the wrap; active when the wrap committed: mk-a; active after both: mk-b
    worker isolation seen in every transaction: read committed
    forced 10/10 (second session seen in a Lock wait on the first and waited >= 300 ms)
    violations (from the database) 0/10; client-side cross-check disagreements 0
  case 2 (activation holds lock, wrap arrives)
    round 1: wrap session while the other holds its lock: Lock/transactionid, blocked by the first session
    round 1: wrap waited 459 ms, activation waited 1 ms
    round 1 (database): wrap row key mk-b; activation mk-a->mk-b committed BEFORE the wrap; active when the wrap committed: mk-b; active after both: mk-b
    worker isolation seen in every transaction: read committed
    forced 10/10 (second session seen in a Lock wait on the first and waited >= 300 ms)
    violations (from the database) 0/10; client-side cross-check disagreements 0

== control
  case 1 (wrap holds lock, activation arrives)
    round 1: activation session while the other holds its lock: not waiting
    round 1: wrap waited 1 ms, activation waited 2 ms
    round 1 (database): wrap row key mk-a; activation mk-a->mk-b committed BEFORE the wrap; active when the wrap committed: mk-b; active after both: mk-b
    worker isolation seen in every transaction: read committed
    forced 0/10 (second session seen in a Lock wait on the first and waited >= 300 ms)
    violations (from the database) 10/10; client-side cross-check disagreements 0
  case 2 (activation holds lock, wrap arrives)
    round 1: wrap session while the other holds its lock: Lock/transactionid, blocked by the first session
    round 1: wrap waited 463 ms, activation waited 2 ms
    round 1 (database): wrap row key None; activation mk-a->mk-b committed BEFORE the wrap; active when the wrap committed: mk-b; active after both: mk-b
    worker isolation seen in every transaction: read committed
    forced 10/10 (second session seen in a Lock wait on the first and waited >= 300 ms)
    violations (from the database) 10/10; client-side cross-check disagreements 0

== summary
  PASS  singleton control row (FOR SHARE vs FOR UPDATE on vault_state)
  FAIL  old pairing (FOR KEY SHARE / FOR SHARE on master_keys vs plain UPDATE)  [negative control: must FAIL]
```

The run's exit status is 0 only when both singleton cases are forced in every round with 0 violations,
the old pairing fails, and no worker raised. (The old pairing's case 1 is 0/10 forced by design: its
activation never waits, which is the defect.)

### Master-key backup and restore (local file only)

```
[backup] master key backup and restore (local file)
  master key file removed, no restore: 0/100 readable
  restore with wrong passphrase: refused: backup passphrase wrong or backup altered
  restore with right passphrase: 100/100 readable
```

### Clause 3 — no plaintext in logs

```
[3] plaintext in logs
  grep sentinel (planted value in a decoy file): 1 hit (must be 1)
  log lines 911346; masked careless lines [REDACTED] 26030
  hits in logs: {'planted': 0, 'planted b64': 0, 'planted hex': 0, 'any canary': 0, 'any canary b64': 0, 'any canary hex': 0}
  hits in pg_dump of the vault database (2123625 bytes): {'planted': 0, 'planted b64': 0, 'planted hex': 0, 'any canary': 0, 'any canary b64': 0, 'any canary hex': 0}

== summary
  PASS  1 rotation: zero failed reads, overlap measured, nothing left on old key
  PASS  AAD: swapped ciphertext refused (same tenant and across tenants)
  PASS  2 deletion: deleted tenant's ciphertext unreadable, others intact
  PASS  2b backup copy dead once its master key is destroyed
  PASS  backup: restore brings reads back; wrong passphrase refused
  PASS  3 logs: no plaintext (grep proven by sentinel)
  PASS  3b database dump: no plaintext
== PASS
```

Every stored value is fake and starts with `OAFCANARY`, so the "any canary" search covers every
secret, not only the planted one. Readers deliberately logged the plaintext (every 50th read) and its
base64 (every 101st) through the application logger, as a careless caller would; the filter masked
them (the `[REDACTED]` count).

### Negative controls — each must print FAIL

`retire-early` in full (`outputs/local-retire-early.txt`). Its "0 tenant keys re-wrapped … rows still
on old key after: 0" is the control's own bug: with the old key gone, it relabels rows it can no longer
open, so the count of rows on the old key reads zero while every one of them is lost. That is why the
product's destroy condition (point 3a) is never the row count alone.

```
$ measure.py --provider local --control retire-early
== vault spike  provider=local  control=retire-early  tenants=3000x3 readers=8
seeded 3000 tenants / 9000 secrets under mk-42b050169511 in 90.4s

[1] rotation while reading
  master rotation mk-42b050169511 -> mk-e605f24017f9: 0 tenant keys re-wrapped in 26.60s; rows still on old key after: 0
  tenant-key rotation: 300 tenants, 0 secrets re-encrypted in 3.16s; secrets still on v1 after: 900  tenants that failed: {'tenant key failed authentication': 300}
  reads total 1143775  baseline 74535  during master rotation 915298  during tenant-key rotation 104530
  master key seen by reads during master rotation: {}
  failed reads: during master rotation 915298  during tenant-key rotation 104530  whole run 1069232  {'master key': 478245, 'tenant key failed authentication': 590987}
  read latency ms p50/p99: baseline 0.29/0.71  during master rotation 0.22/0.35
  writer (new tenant + secret every 10ms, whole run): ok 1040 failed 1 {'VaultError': 1}
  WARNING: too little overlap between reads and rotation to count as a measurement

(control breaks the stored keys on purpose; later sections skipped)

== summary
  FAIL  1 rotation: zero failed reads, overlap measured, nothing left on old key
== FAIL
```

The others, the lines that matter (full output in `outputs/`):

```
$ measure.py --provider local --control nonatomic
  failed reads: during master rotation 130  during tenant-key rotation 0  whole run 130  {'tenant key failed authentication': 130}
  FAIL  1 rotation: zero failed reads, overlap measured, nothing left on old key

$ measure.py --provider local --control leaky-logger
  grep sentinel (planted value in a decoy file): 1 hit (must be 1)
  log lines 1010833; masked careless lines [REDACTED] 0
  hits in logs: {'planted': 3, 'planted b64': 0, 'planted hex': 0, 'any canary': 19338, 'any canary b64': 9575, 'any canary hex': 0}
  FAIL  3 logs: no plaintext (grep proven by sentinel)

$ measure.py --provider local --control no-aad
  same tenant, t02999 s1 ciphertext in s2's row: DECRYPTED (other row plaintext)
  across tenants, t02998 key+ciphertext in t02997's rows: DECRYPTED (other row plaintext)
  FAIL  AAD: swapped ciphertext refused (same tenant and across tenants)

$ measure.py --provider local --control soft-delete
  deleted 50 tenants; captured ciphertexts 150; wrapped keys left in the live database 50
  captured ciphertexts readable with everything the live system holds: 150/150
  FAIL  2 deletion: deleted tenant's ciphertext unreadable, others intact
```

## Decision

**Envelope encryption: a per-tenant, versioned AES-256-GCM data key, stored only wrapped by a master
key; the master key is a local file on a self-hosted install and a KMS key on the hosted version,
behind one interface (`wrap`, `unwrap`, `create_key`, `set_active`, `destroy`).** Every wrap and every
encryption binds its row through associated data.

1. **Storage.** `tenant_keys(tenant_id, key_version, master_key_id, wrapped_dek, encryptions)` and
   `secrets(tenant_id, secret_id, key_version, nonce, ciphertext)` with a foreign key from the secret
   to its key version, `ON DELETE RESTRICT`, and `master_keys(key_id, state, activated_at,
   retired_at, backup_confirmed_at, destroyed_at)` recording each master key's life, and a singleton
   control row `vault_state(id = 1, active_key_id)` that is the one source of which master key is
   active and the row the wrap/activation locks are taken on (point 3b). A
   read is **one statement** joining the secret to its key row, so it always sees a matching pair.
   Fresh random 96-bit nonce per encryption. `encryptions` is incremented in the same transaction as
   every encryption under that data key, and the key is rotated well before 2^32 (the random-nonce limit
   for AES-GCM); a tenant will not get near it, but the counter makes it a check rather than an
   assumption. Incrementing it on every write makes the tenant-key row a hot row: concurrent writes for
   one tenant queue on its row lock, and tenant-key rotation's `FOR UPDATE` contends with them. So a
   writer allocates counts in blocks (e.g. reserve 1,000 per process, re-reserve when used), which keeps
   the bound conservative and touches the row once per block. The master key wraps one data key per tenant-key version and per rotation, so its wrap
   count stays orders of magnitude under the limit without a counter.
2. **Associated data.** Tenant-key wrap: `{"purpose":"oaf/tenant-key/v1","tenant_id","key_version"}`
   (the KMS encryption context on the hosted version). Secret: `oaf/secret/v1 \0 tenant_id \0
   secret_id \0 key_version`. The `v1` labels version the format, so a later scheme can be told apart.
   Associated data stops a ciphertext moving to **another** row; it cannot stop an older ciphertext of
   the **same** row (same tenant, secret and key version) being written back, for example by restoring
   one row from an old backup. That rollback is a database-integrity question (who can write the
   table), not one the cipher answers.
3. **Master-key rotation**, in this order: create the new key; make it loadable by every process
   (the file is on the shared key volume, or every service identity is granted the KMS key) **before**
   it becomes active; make it active (new wraps use it); re-wrap each tenant-key row in its own
   transaction, both columns in one `UPDATE`; mark the old key **retired**; destroy it only under the
   condition of point 3a. A row that will not unwrap is skipped, reported and keeps the old key alive,
   never dropped. The `retire-early` and `nonatomic` controls show what each rule prevents. On the KMS
   adapter, the key id inside the KMS ciphertext blob is checked against the row's `master_key_id`
   before unwrapping and a mismatch is reported as a damaged row; the spike's adapter read the key id
   from the blob only and did not make that check.

   3a. **One destroy condition for a retired master key**, used everywhere in this ADR (points 3, 6,
   6a, 7, 8 and Consequences). **Self-hosted: all four conditions below must hold. Hosted (KMS): the
   first, second and fourth must hold, the third does not apply, and in its place the new KMS key must
   be enabled and unwrapping for every service identity.**
   - **zero rows** reference it, counted after the grace period, **and**
   - **backup retention R has elapsed since it was retired**, so no backup still within retention was
     wrapped by it, **and**
   - **the new active key's backup is confirmed** (point 7), so destroying the old key never leaves the
     install with no recoverable key — **self-hosted only; hosted: not applicable, the KMS holds the
     key** — **and**
   - **the grace period G of point 3b has passed** since retirement.

   So the gate is: **self-hosted** — zero rows after G, R elapsed, new key's sealed backup confirmed,
   G elapsed; **hosted (KMS)** — zero rows after G, R elapsed, G elapsed, and the new KMS key enabled and
   unwrapping for every service identity; then the key is scheduled for deletion and is gone W days
   later (point 6a).

   The spike destroyed at zero rows only — it measured R = 0 and G = 0.

   3b. **Activation and destruction across hosts, replicas and caches.** A writer on another host, or
   one holding a cached "active key" value, can wrap a new tenant key under the old master after the
   rotation's count reached zero. So the **active key id lives in the database**, in the singleton
   control row `vault_state(id = 1, active_key_id)`, and both paths lock that one row inside their own
   transaction (READ COMMITTED):
   - **wrap:** `SELECT active_key_id FROM vault_state WHERE id = 1 FOR SHARE`, then wrap under that key
     and commit;
   - **activation:** `SELECT … FROM vault_state WHERE id = 1 FOR UPDATE`, then `UPDATE vault_state SET
     active_key_id = <new>` and the `master_keys.state` changes, in **one** transaction.

   `FOR SHARE` and `FOR UPDATE` on the same row conflict, so the two serialise: a wrap holding its lock
   makes activation wait and commits under the old key **before** activation commits (then the
   rotation's count sees and re-wraps it); a wrap arriving while activation holds its lock waits and,
   because the row it waited on still matches `id = 1`, reads the **new** key id. Measured below
   ("Lock pairing for activation"): 10/10 rounds per case observed blocked on the other session's lock,
   0 violations by database commit order. The earlier pairing is the negative control: `FOR KEY SHARE` on
   the `master_keys` row does not conflict with the `FOR NO KEY UPDATE` an ordinary `UPDATE … SET
   state` takes, so activation committed while the wrap still held its lock (10/10 rounds wrapped under
   a retired key); and a wrap waiting with `… WHERE state = 'active' FOR SHARE` re-checked only the row
   in its snapshot, found it retired, and got **zero rows** (10/10).

   Destruction waits a **grace period G ≥ longest transaction + replica lag + data-key cache TTL**
   after retirement, then **re-counts** rows on the old key; a non-zero count resumes re-wrapping and
   restarts G. The spike's rotation run read the active key from a file per process and counted once;
   the lock pairing is measured on its own (two sessions), the grace period across hosts is not.
4. **Tenant-key rotation**: insert the new version and move `current_key_version` in one transaction;
   re-encrypt each secret in its own transaction; delete the old version, which the foreign key refuses
   while any secret still uses it. Triggered by a tenant admin, on a schedule, and before a data key
   approaches the AES-GCM random-nonce limit (2^32 encryptions per key; a tenant will not get near it,
   but the counter is cheap).
5. **Tenant deletion** deletes the tenant's secrets and **all** its key versions in one transaction.
   That is the crypto-shred: every other copy of the ciphertext — replica, dump, log of a bug — is dead
   at that moment.
6. **The backup limit, and how it closes.** A database backup taken before the deletion still holds the
   tenant's *wrapped* key, and with the current master key it opens (measured: 150/150). It closes when
   the master key that wrapped that backup is destroyed (measured: 0/150). So: **rotate the master key
   on a schedule (every P days) and destroy each retired master key once the backup retention R has
   passed since its retirement** — that is, under the full condition of point 3a. A deleted tenant's secrets are then unreadable in every backup within
   **P + R** days of deletion (plus G, which is hours), and no restorable backup is lost, because a
   backup older than R is already past retention. The platform states the bound on the tenant-deletion
   screen instead of promising immediate erasure from backups.

   6a. **The bound per deployment, stated as a limit, not a clause failure.**
   - **Hosted (KMS): P + R + W**, where W is the KMS scheduled-deletion waiting period (7–30 days on the
     common services) between scheduling a retired key's deletion and the key being gone. The deletion
     screen shows P + R + W.
   - **Self-hosted: P + R, conditional on the operator destroying retired sealed master-key backups.**
     The operator's downloaded sealed backups (point 7) are copies of the master key outside the
     platform's reach; one kept past R, with a database backup from its era, undoes the deletion. The
     screen says the bound holds only if retired backups are destroyed, and platform health lists every
     retired master key whose sealed backup is past R and should now be destroyed.
7. **Master-key backup (self-hosted).** The setup screen generates the master key and has the operator
   download it sealed under a passphrase they choose (scrypt KDF, AES-256-GCM, associated data naming
   the key id and format). The backup is confirmed only when the operator proves they hold it — by
   uploading it back with the passphrase, which the platform unseals and compares — not by ticking a
   box. The confirm and restore flows validate the backup's `key_id` against the key-id format
   (`mk-` plus 12 lowercase hex characters) and against the `master_keys` table **before** it is used
   in any file path, so a crafted backup cannot write outside the key directory. Until then, and after every master rotation until the new key's backup is confirmed, platform
   health shows the standing warning (6.3). Restore = import the sealed file with the passphrase. The
   setup screen says in plain words that a lost master key and a lost backup mean every stored secret
   is gone. The backup command (6.15) includes the sealed master-key backups for every master key still
   within retention, and **never** a retired key past R — otherwise the backups would carry the means
   to undo the crypto-shred in point 6.
8. **Hosted: KMS.** The master key is a KMS key; the vault only calls Encrypt/Decrypt with the
   encryption context of point 2, so the key material never leaves the KMS and every unwrap is in the
   KMS audit log. Rotation follows point 3 with a **new KMS key**, not the KMS's built-in automatic
   rotation: built-in rotation keeps old key material forever to decrypt old ciphertext, which would
   leave point 6 open. A retired KMS key is scheduled for deletion when the condition of point 3a holds,
   and is gone W days later (point 6a). Unwrapped data keys may be
   cached in memory for a short TTL to bound KMS calls; a cache delays both rotation's retirement and
   a deletion's effect by at most that TTL (not measured).
9. **Logs.** The vault never formats a plaintext into a message, an exception or an audit record. As a
   second line, every log handler carries a filter that masks every secret value the process has
   handled, in plain, base64 and hex form. Plaintext lives only in the memory of the service using it
   for one operation (6.3) — **so the filter must not keep plaintext.** The spike's filter did: it held
   every value and its encodings in a process-wide dict for the life of the process, which contradicts
   this point. The product's filter stores, per form, only a **keyed hash** (HMAC with a per-process
   random key that is never persisted): an index from (keyed hash of the first 8 characters, length) to
   the keyed hash of the full form. Scanning a message hashes each 8-character window, and on an index
   hit hashes the candidate span of **every** length recorded for that prefix and compares. The cost is
   linear in the message length times the number of distinct lengths sharing a prefix hash; with
   secrets of a few lengths that is a small constant, but many secrets sharing one 8-character prefix
   (a vendor's `sk-live-…` style) multiply it, so phase 1 measures it against the linear-time
   requirement of Consequences. Entries also expire (a bounded,
   time-limited set), since a value is only at risk while the operation that used it is running. This
   filter design is not measured here (no re-run); phase 1 measures it with the same planted-value scan.

10. **Master key on disk (self-hosted).** The key file lives **outside the database volume and outside
    the backup set** (its own volume), owned by the service user, file mode `0600`, directory `0700`. If
    the active key file is missing or unreadable at boot, the vault **fails closed**: the service starts
    without vault access and platform health shows an error naming the missing key id. It **never**
    generates a new master key automatically — only the setup screen does, once, on an install with no
    secrets — because a silently generated key makes every existing secret unreadable and hides the
    loss.

## How it meets each clause

- **Per-tenant keys under a master key** — each tenant has its own data key, stored only as
  `wrapped_dek` under the master key (local file or KMS); the associated data refuses a key or a
  ciphertext moved into another tenant's or another secret's row (AAD section).
- **Rotation without downtime** — master rotation re-wrapped every tenant key while 8 readers
  read continuously: **0 failed reads** out of 525,382 (local) and 464,978 (KMS) reads inside the
  rotation window, both keys seen by readers, 0 rows left on the old key, 0 writer failures; tenant-key
  rotation likewise 0 failed reads. The two broken rotations fail (controls).
- **Tenant deletion destroys its key** — after deletion **0 wrapped keys** for the deleted tenants
  remain in the live system, so **0/150** captured ciphertexts open (the `soft-delete` control, which
  keeps the key rows, opens 150/150); 200/200 other tenants still read. Copies in database backups close
  when their master key is destroyed (points 3a, 6, 6a), measured 150/150 → 0/150 with R = 0.
- **No plaintext in logs** (brief) — 0 hits for the planted value and for every secret's canary, in
  plain, base64 and hex, across 911,346 log lines including 26,030 deliberately careless lines;
  0 hits in a `pg_dump` of the database; the grep proven by a sentinel and by the leaky-logger control.

## Not measured

- **A real KMS.** The KMS adapter ran against an in-process stand-in shaped like a cloud KMS API.
  Latency, throttling, permissions, regional outages and the cost of a call per read are unmeasured;
  so is the data-key cache of point 8 and its effect on deletion and rotation timing.
- **Several hosts.** Readers were 8 processes on one host sharing one key directory. Distributing a
  new master key to replicas on other hosts before activation (point 3) is a deployment step, not
  measured. The spike also measured only **R = 0, G = 0** (destroy at zero rows).
- **A crash during rotation.** Each row is re-wrapped in its own transaction, so a restart should only
  need to re-run the rotation; not exercised.
- **Scale.** About 3,100 tenant keys per rotation. Time grows with rows (one transaction each); the
  measured rate on a contended box is not a prediction for a quiet one.
- **What the log filter cannot see.** Composite encodings (a Basic-auth header of `user:password`),
  URL-encoding, fragments of a secret, secrets shorter than 8 characters, values never handled by
  that process, and anything printed to stdout or a traceback outside `logging`. Inside `logging`, the
  spike's filter rewrote only the message: **`exc_info` and `stack_info`** are formatted later by the
  handler and pass unmasked, and a handler the filter is not attached to (a library's own handler, a
  third-party sink) is not covered. The phase 1 log scan must include a `log.exception(...)` case whose
  exception message carries the planted value. Run outputs, LLM prompts and audit records (6.3) are
  separate paths, not tested here.
- **The keyed-hash, expiring filter of point 9.** Decided, not built; the spike's filter kept plaintext.
- **Several hosts and the grace period (point 3b).** The lock pairing on `vault_state` is measured
  (two sessions, one Postgres); it was not wired into the rotation run, which read the active key from a
  file and counted rows once. The grace period G across hosts, replicas and caches is untested.
- **Tenant-key rotation with concurrent writes to the same tenant.** The spike's writer only created
  new tenants. A write that reads `current_key_version` just before a rotation moves it can race the
  re-encryption and the old version's delete (a `ForeignKeyViolation`, or a secret left on the old
  version); the product either takes the tenant's row lock in both paths or retries the write. Not
  exercised.
- **The backup confirm and restore flows.** The spike measured export, removal and import of the
  sealed backup; the upload-unseal-and-compare confirmation and the `key_id` validation of point 7 were
  not built.
- **The KMS blob key-id check of point 3** and the **per-data-key encryption counter of point 1** —
  decided, not built.
- **Memory.** Python cannot reliably wipe a plaintext or a data key from memory; plaintext in process
  memory, swap and core dumps is not addressed by this scheme. The credential broker spike (ADR 0019)
  covers what reaches a run's box.
- **Write-only API, read audit, kinds of secret** (6.3) — product behaviour for phase 1, not part of the
  scheme.
- **Backup tooling.** Point 6 depends on backups actually expiring at R and on retired master-key
  backups being destroyed by the operator on a self-hosted install; the platform can tell the operator
  which ones, it cannot reach copies kept elsewhere.
- **scrypt cost.** The spike used n=2^15, r=8, p=1 for speed; the product should set the cost from a
  measurement on the smallest supported machine.

## Consequences

- M3 owns two tables and a master-key interface with two implementations; nothing else in the platform
  holds a key or a wrapped key.
- Rotation is an online, resumable background job with a progress count (rows left on the old key),
  shown in platform health; "destroy old key" is gated on the four-part condition of point 3a (zero
  rows after the grace period, R elapsed since retirement, the new key's backup confirmed, G elapsed),
  never on the row count alone.
- Tenant deletion is immediate for live data and bounded for backups by P + R + W on the hosted
  version and by P + R on a self-hosted one (conditional on retired sealed backups being destroyed),
  and the UI says so. Choosing P, R and G is an operations decision for phase 1.
- The backup command and the setup screen carry real weight: on a self-hosted install the sealed
  master-key backup is the only recovery path, and a retired one kept forever defeats deletion;
  platform health lists the ones past R.
- The master-key file needs its own volume, outside the database volume and the backup set (point 10);
  the install layout (6.15) has to provide it.
- Every log handler in every service must carry the masking filter, applied to the fully formatted
  record including `exc_info` and `stack_info`; phase 1's tests scan logs and API responses for the
  planted value, including a `log.exception` case (phase 1 plan, task 6).
- The hosted version needs a KMS and must not use its automatic key rotation for this key.
- The masking filter is on the hot path of every log line, so it must be linear in the message
  length, not in the number of known secrets. The spike's first version compared every known value
  against every message (27,000 forms after seeding) and slowed every run several-fold; the version
  measured indexes the values by their first 8 characters.

## Amendments (2026-10-29)

Applied by the architecture document ([`../README.md`](../README.md)).

1. **Installation keys** (ADR 0006 A4 and rule 7). The installation's own data keys (`installation_keys`,
   protecting installation secrets such as the object-storage credential, sign-in client secrets and
   email delivery) are covered by point 3 (master-key rotation re-wraps them, with the same skip-and-report
   rule), point 3a (the zero-row count before destroying a master key includes them) and point 3b (their
   wraps take the `vault_state` `FOR SHARE` lock). `vault_state` gains `active_installation_key_version`
   (Task 8A ruling: the current version's home). The first installation key is created with the first
   master key. An installation-key rotation operation exists (contracts C31).
2. **Rotation and backups** (contracts C31). Master-key rotation is scheduled every P days as
   installation maintenance (`run_scheduled_master_rotation`, under the maintenance role — **amended
   2026-11-01: under M3's service login `oaf_vault_service`**, amendment 6). Sealed
   master-key backups are stored on the master-key volume at confirmation, never in the database, and
   removed when their key is destroyed. The KMS blob's key id is checked on unwrap, and same-tenant writes
   during a tenant-key rotation take `tenant_key_state` `FOR SHARE` paired with the rotation's lock.
3. **Sealed installation values** (contracts C34). `M03.seal_installation_value` /
   `open_installation_value` encrypt small installation values (TOTP seeds, queued email link tokens)
   under the installation key, each with its purpose (`totp_seed`, `email_link`) and context; `oaf-auth` may
   use only `totp_seed`, through M3's internal call.
4. **Where the vault runs** (contracts C49; ruling R23). M3's code and the master key run only in
   `oaf-api`. `oaf-auth` reaches the vault only through M3's internal calls (ADR 0020) and holds no
   database grant on any M3 function; a sign-up's new tenant key is created and stored in `oaf-api` by
   `M03.create_tenant_key_for_signup` after the sign-up transaction commits (Ruling (2026-10-29) T11).
5. **File keys** (ADR 0006 rule 5; Task 8C ruling). M3 owns the wrapped per-file keys (`file_keys`, with
   their foreign key to `tenant_keys` inside M3); M18 holds a handle. Tenant deletion destroys them with
   the tenant's keys (point 5); tenant-key rotation (point 4) re-wraps them, one row per transaction, and each
   wrap counts against the tenant key's `encryptions` counter (ADR 0006 rule 5).
6. **Installation-scope writes** (2026-11-01; maintainer decision on oaf-api#11; contracts M03 section 2,
   *Installation-scope writes*, README A111–A122). The master-key table, `vault_state`, the installation
   keys and secrets, the cross-tenant re-wrap of `tenant_keys` and the installation-scope outbox events
   are written only through twelve `SECURITY DEFINER` functions owned by `oaf_vault_installation`. Point
   3b's locks are kept inside them: activation, installation-key rotation and destruction take
   `vault_state` `FOR UPDATE`; every re-wrap and re-encryption takes it `FOR SHARE` and refuses a key that
   is no longer active. Point 3's order is kept: register the new key `pending`, make it loadable, activate,
   re-wrap one row per transaction (a row that will not unwrap is skipped and reported), retire. Point 3a
   is re-checked by the destroy definer under the lock. The scheduled rotation of point 6 runs in `oaf-api`
   under M3's own service login `oaf_vault_service`, not the maintenance role: `oaf_maint`'s credential is
   held by the operator and never by a service (ADR 0014 *Amendments* item 3), so no scheduled job could
   use it.
