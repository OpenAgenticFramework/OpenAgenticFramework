# ADR 0017: Remote-runner protocol

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): the design amendment below is applied to design 6.3; watcher and other platform-side outbound
> fetches use M10's `proxy_fetch` with the address check (contracts C15 as replaced by C42); a remote
> run's run credential is bound to its runner id (`oaf.credentials.bound_runner_id`,
> `M01.bind_run_credential`) and admitted only with the runner id M12's gateway sets from a verified
> `oaf-runner` service identity (C50).

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31)** (phase 0, 2026-10-29; revised 2026-10-29 in fix rounds 1–3). Settled on paper; built and tested in phase 6 (task 1b). ADR 0022
covers the program's language, packaging and service installation.

## Question

How does a machine outside the platform (a fleet machine, a tenant's server, a GPU or macOS host)
register, receive jobs, report liveness and run boxes, following GitHub's self-hosted-runner pattern
without copying its configuration, and fitting ADR 0019's mutual TLS and broker-token binding and
ADR 0014's database-derived tenant?

## Must satisfy (verbatim)

From design section 12, "Remote-runner protocol":

> Registration by one-time token giving a revocable machine identity; outbound-only HTTPS, jobs pulled not pushed; labels and runner groups; a runner that disappears is detected within a minute

Related lines: "A tenant's runner never receives another tenant's jobs." "Ephemeral by default."
"the platform still never sends it a long-lived secret." (6.10) "A runner machine holds its own
**machine identity** only (a certificate issued at enrollment, rotated automatically, revocable from
the UI)" (6.3).

## What is borrowed from GitHub's runner

From GitHub's documentation and the open-source `actions/runner` (MIT), as I understand them:

- **Registration token → durable credential.** A short-lived registration token (one hour) is used
  once by `config.sh`; the runner generates its own key pair, keeps the private key locally and
  registers the public key. Afterwards it authenticates with that key, not the token. **Borrowed**,
  with an X.509 client certificate instead of signed client assertions, because ADR 0019 already
  binds broker tokens to a runner certificate over mutual TLS.
- **Sessions and long-poll.** The runner opens a session and long-polls for messages (about 50 s per
  poll); a job is acquired and its lock renewed while it runs. **Borrowed**, simplified to one
  HTTPS endpoint.
- **Labels** (`self-hosted`, OS, architecture, custom), **runner groups**, **ephemeral** runners (one
  job, then deregister), **self-update** and **service install** scripts. **Borrowed.**
- **Not borrowed:** per-message encryption with a session key (we rely on mutual TLS end to end), the
  job's full workflow definition sent to the runner (ours receives only a box spec), and GitHub's
  offline timing, which I have not verified.

## Options considered

1. **HTTPS long-poll pull over mutual TLS** (chosen). Works through NAT and most firewalls with no
   inbound port; uses the same Postgres job claim as the platform's own workers; nothing new to run.
   Cost: a held request per idle runner, and up to one wake-up interval of latency.
2. **A message queue the runner subscribes to** (NATS, RabbitMQ or MQTT exposed to the internet).
   Lower latency, push-like. But it adds a stateful service to every install (ADR 0015 chose no extra
   service), exposes a broker to the internet, and moves the tenant wall into the broker's ACLs, a
   second implementation of isolation outside the database.
3. **A WebSocket the runner keeps open.** Same outbound property, lower latency; idle-connection
   timeouts in proxies and load balancers make reconnect logic the main work. Possible later as an
   optimisation behind the same messages.
4. **Signed client assertions (JWT) instead of mutual TLS.** Survive TLS-terminating proxies on the
   runner's network, as GitHub's do. Rejected for now only to keep one runner identity mechanism with
   ADR 0019; listed under *What this does not settle*.

## Decision

**Outbound-only HTTPS long-poll over mutual TLS, with a certificate identity issued at registration,
jobs claimed in Postgres, and heartbeats that make a silent runner offline within 45 seconds.**

1. **Registration token.** An operator (installation scope) or tenant admin (tenant scope) creates a
   token in the UI or API. It is a platform-issued credential (6.1): shown once, stored as a hash,
   expires after one hour, single-use, and records scope (installation or one tenant), runner group,
   custom labels and whether the runner is ephemeral.
2. **Register.** `oaf-runner register --url … --token …` generates an ECDSA P-256 key pair locally,
   sends a certificate signing request with automatic labels (`linux`/`macos`, `x64`/`arm64`,
   `docker`, `gpu` when detected) and its version. The platform consumes the token atomically and
   creates the runner row through a definer function that takes **scope and tenant from the token
   row**, never from the request (the ADR 0014 rule). The **runner CA**'s private key is an
   installation-scope vault secret, encrypted under the installation's data key (ADR 0016; the
   "in the vault under the installation" row of 6.2), and never leaves M3; M3 signs a client
   certificate valid **7 days**, subject `oaf-runner/<runner_id>`. This CA is a trust root of its
   own, separate from the internal service CA of ADR 0020.
3. **Identity on every request.** The runner endpoint (its own hostname, TLS terminated by `oaf-runner`'s
   gateway, TCP pass-through at any load balancer) requires a client certificate that chains to the
   runner CA, takes the **runner id** from its subject, and checks on each request that the runner row
   exists, is live and is not revoked **and that the certificate's fingerprint equals the one recorded
   on that row** — the current fingerprint, or the previous one during a renewal overlap. The
   resulting runner id is the **channel's runner id** for that connection. **Revocation is a row
   update**, effective on the next request; no revocation list.
   - **Renewal.** The runner renews its certificate over the same mutual TLS channel when under half
     its life remains (about every 3.5 days; rotated automatically, 6.3). **Only a channel authenticated with
     the current fingerprint may renew**; a request made with the previous certificate during the
     overlap is served but refused for renewal, so an old key can never mint a successor. The platform records the new
     fingerprint as current and keeps the old one as previous until the runner's first request with
     the new certificate, or 24 hours, whichever is first. Renewal does not change the runner id.
   - **What a stolen runner-CA key gives an attacker.** On its own, neither a new runner nor an
     existing one: a certificate it forges for a runner id with no live row is refused, and one forged
     for a live runner id has a fingerprint that is not recorded on that row, so it is refused too.
     Fingerprints are recorded only by the platform, at registration (which consumes a one-time token)
     and at renewal (which requires the current certificate's private key over its own channel). So
     impersonation needs the CA key **and** either a runner's current private key or write access to
     the runner table. The CA key still matters (rotate it if it leaks), but it is not sufficient.
4. **Pull.** `POST /runner/v1/poll` with free capacity. The server holds the request up to **30 s**,
   woken by ADR 0015's coalesced notifications with a 2 s backstop poll, and returns at most one
   assignment or `204`. Assignment is a definer function with `FOR UPDATE SKIP LOCKED` that matches a
   queued remote job only if: its required labels are a subset of the runner's labels; and either the
   runner is tenant-scoped **and the tenants are equal**, or the runner is installation-scoped and its
   group admits the job's tenant and agent or workflow. Tenant on both sides comes from database rows.
5. **Labels are server-side.** Custom labels are set at registration or by an admin. Automatic labels
   reported later are compared and a mismatch is flagged, never adopted, so a runner cannot claim a
   label to attract jobs.
6. **The assignment** carries: run id, a lease with a **fencing generation**, a digest-pinned platform
   image, limits, routes for the box's bound connections, and the run's **run token and broker token,
   both bound to this runner's id** (ADR 0019 item 5), checked against the live runner row on every
   use, so they survive certificate renewal and die with revocation. A token is accepted only when its
   bound runner id equals the **runner id of the mutual TLS channel** it arrives on (point 3) **and**
   the run is currently assigned to that runner under a current lease; the comparison never uses
   anything in the request body or headers the runner sends. So a token copied off the machine is
   useless. On the runner, the box-address half of ADR 0019's binding still applies: the runner's local
   endpoint accepts a run's tokens only from that run's box address on that run's per-run network, and
   forwards on the run's behalf only over its own channel. **Credentials reach
   a remote run only brokered or minted** (6.3, ways 1 and 2); minted tokens expire within one hour.
   **Injection (way 3) is not available on remote runners** of either scope: see point 12.
7. **Running.** A fresh container per run on a per-run network with the runner's local broker
   endpoint (ADR 0019 item 5); box traffic to the platform API and broker goes out through the runner
   over mutual TLS. Events carry the run id (6.10), so one trace covers several machines. Default
   capacity is **one job at a time**; installation-scoped runners that serve several tenants hold
   each job's tokens in one per-job object dropped at job end (ADR 0014, *open bug class*).
8. **Heartbeats and offline.** The runner sends `POST /runner/v1/heartbeat` every **10 s**, carrying
   its current leases; a held poll counts as liveness. A sweeper every 5 s marks a runner **offline
   when last seen is over 45 s ago**, so detection is at most about 50 s. Its leases expire with it and
   the run is resumed elsewhere or failed with a reason under ADR 0013's lease rules and the operation
   ledger's "outcome unknown" (6.10). "Last seen" is the time the platform **received** the runner's
   last request (any request), recorded server-side; the runner's clock is never used.
9. **Fencing.** Every runner call names its lease generation. A runner that comes back after being
   declared offline gets `409` for a stale lease and must destroy that box at once, so a run is never
   driven by two machines.
10. **Ephemeral and removal.** An ephemeral runner's identity is revoked when its one job ends.
    Removal from the UI revokes the row; the runner's next call fails and it stops.
11. **Version.** Each response carries the version the release manifest pins (ADR 0021); a runner below
    it finishes its job, updates (ADR 0022) and restarts. Too old a runner is refused new jobs.
12. **No injected secrets on remote runners.** A connection marked "enters the box" (6.3, way 3) is
    long-lived by nature, so it is **refused on every remote runner**, tenant-scoped and
    installation-scoped alike. Publishing an agent or workflow that targets remote-runner labels and
    binds such a connection is refused with a clear error; the claim function also refuses to assign a
    job whose run binds one (a second, independent check). Such work runs on the platform's own
    runner.

### Design amendment (applied to design 6.3 on 2026-10-29)

Design 6.3 says "**Remote runners** (6.10) follow exactly the same three rules." This ADR amends it
to: **remote runners follow the same rules, except injection, which is not available on them.**
Remote runners receive only brokered and minted credentials.

## How the decision meets each clause

| Clause | How |
|---|---|
| Registration by one-time token | Hashed, single-use, one-hour token, consumed atomically (points 1, 2) |
| giving a revocable machine identity | Locally generated key, 7-day certificate from a vault-held CA, checked against its row on every request; revoke is a row update (points 2, 3) |
| outbound-only HTTPS | The runner only makes HTTPS requests; it opens no port (points 3, 4) |
| jobs pulled not pushed | Long-poll `poll`; the server never connects to the runner (point 4) |
| labels and runner groups | Server-side labels as a subset match; installation runners admit tenants and definitions by group (points 4, 5) |
| a runner that disappears is detected within a minute | 10 s heartbeat, offline after 45 s, sweeper every 5 s: at most about 50 s (point 8) |
| A tenant's runner never receives another tenant's jobs | Tenant equality checked inside the claim function, from rows (point 4) |
| Never a long-lived secret | Run and broker tokens are per run and bound to the runner id; minted tokens expire within an hour; injected ("enters the box") connections are refused on every remote runner at publish and at claim (points 6, 12; design amendment) |

## What this does not settle

- Runners behind TLS-intercepting proxies, which break mutual TLS; signed assertions (option 4) are
  the fallback if a real user needs it.
- Native macOS work (e.g. an iOS SDK): boxes are Linux containers, so a `macos` runner runs Linux
  boxes on a macOS host. Running jobs natively or in macOS VMs is open (ADR 0022).
- The 30 s hold, 10 s heartbeat and 45 s threshold are proposals; phase 6 measures them, including
  with many idle runners.
- Caches (images, repository mirrors) and their eviction.

## Consequences

- **`oaf-runner`:** runner gateway (mutual TLS), registration, poll, heartbeat, sweeper, the claim and
  register definer functions under ADR 0014's guard.
- **M3:** the runner CA key (installation scope) and a `sign certificate` operation.
- **M6/M8 publish check and M10 claim function:** refuse "enters the box" connections for
  remote-runner targets (point 12); phase 6 tests both refusals.
- **`oaf-remote-runner`:** the client (ADR 0022). **`oaf-kernel`:** the runner message contracts.
- **M16/M10 screens:** registration tokens, runners (idle, busy, offline, labels, version, current run),
  groups.
- **Phase 6 tests** (task 1b) map one to one onto the clauses above.
