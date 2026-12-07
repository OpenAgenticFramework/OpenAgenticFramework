# ADR 0019 — Credential broker and egress proxy (M10)

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)), consolidating:
> ADR 0001 rule 8 (a `sign (SigV4)` injection kind); ADR 0002 rule 11 (a `credential_free` route kind,
> accepted); ADR 0004 point 3 (unauthenticated-request handling); ADR 0017 point 6 (remote broker tokens
> bound to the runner id); the contracts' amendments C2, C7, C8, C29, C41, C42, C57–C59, C63 and C66;
> and the naming correction of rules.md Gap 13 (the runner is **M10**, not M8). See
> [*Amendments (2026-10-29)*](#amendments-2026-10-29) at the end.

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31)** — phase 0 spike, 2026-10-29, revised after
review (fix round 1). Every clause of section 12 was measured met on one machine with Docker. What is
not measured (Kubernetes, remote runners, concurrent load, the product's per-call budget, the refusals of
Decision 6, a real provider) is stated under *Not measured* and is a product requirement tested in M10's
phase 2 suite and load test, and in phase 6 for Kubernetes and remote runners. Evidence:
the `credential-broker` spike, in the maintainers' private notes, not published. Quoted output is from the fix round's output file in `outputs/` there;
the first round's output is kept beside it.

## Question

How does a brokered credential (design 6.3, way 1: "the secret never enters the box") reach the
service it is for, so that the box can call the service — including engine A's coding CLI calling its
LLM provider — while the secret is never in the box, calls to destinations not bound to the run are
refused, and the box has no other way out?

Context from the design: credentials are **brokered first, minted second, injected last**. The box's
outbound traffic goes through the platform's egress proxy, owned by M10, which checks the run token,
checks that the destination belongs to one of the run's bound connections, and adds the credential on
the way out (6.3). By default a box can reach the LLM providers and its connections' services and
nothing else — an allowlist, not an unguessable address (6.10). Remote runners follow the same rules;
they are outbound-only and hold a machine certificate (6.10).

## Must satisfy

From design section 12, verbatim:

> The secret is absent from the box for every brokered call (checked from inside the box); engine A's CLI works through it; adds no more than about 50 ms per call

Measured as (task 9 brief): engine A's coding CLI completes a task with its API address pointed at
the proxy, and a search of the box's environment, files and memory dump finds no planted key; a call
to a host not bound to the run is refused; added latency ≤ 50 ms p95.

## Options considered

1. **A small own proxy** in the platform's language, routing `/c/<connection>/…` to the connection's
   upstream, with the token and binding checks and the credential lookup in its own code. *Measured.*
2. **Envoy** with an external-authorization service (token → bound connections) and a header-mutation
   or credential-injector filter fed by that service. *Not measured* — see Decision.
3. **A transparent TLS-intercepting proxy** (CONNECT or an iptables redirect, with a platform CA
   trusted inside the box) so tools keep their real hostnames. *Not measured.* Rejected on design
   grounds: it puts trust in a CA private key into every box image, must re-sign arbitrary hosts, and
   breaks clients that pin certificates; it buys only "the tool need not change its base URL", which
   every LLM SDK and the engine A CLI already allow.

**How HTTPS is handled (option 1).** CONNECT tunnelling cannot add a header: the proxy sees only
ciphertext. So on one machine the box speaks **plain HTTP to the broker over an internal network that
belongs to that run alone**, and the **broker originates TLS** to the provider (verifying the
provider's certificate, over a pooled connection). The broker token crosses that per-run network in
clear text; the long-lived secret only ever travels inside the broker's upstream TLS. Where the box →
broker hop leaves one machine, it must be TLS (Decision).

## Measurements

Host: a 16-core test machine (16 cores, 31 GB, Docker 29.1.3, Linux `ptrace_scope=1`). Engine A coding CLI
2.1.312 from npm. Mock provider over HTTPS with a private CA; the planted key is generated per run and
mounted only into the broker, mock and bench containers. No real provider key was used.

Networks in the revised spike: `run1net` and `run2net` — one internal network per run, created with
Docker's isolated gateway mode so **the host has no address on them**; each holds one box and the
broker. `upnet` (internal) holds the broker and the provider. Negative controls use `opennet` (a
normal bridge) and `gwnet` (an internal network shared by two boxes, default gateway mode). Boxes run
as an unprivileged user with `NET_RAW` dropped.

The box is configured through the CLI's own settings: its provider base-URL variable points at the
broker's route for the run's LLM connection (`/c/llm`), and its provider API-key variable holds the
run's **broker token** — a token only the broker accepts (Decision).

Three full runs in round 1 and two in fix round 1 gave the same PASS/FAIL verdicts. Two outputs are
committed: round 1's last run (keep-alive added p95 0.49 ms) and fix round 1's last run (0.37 ms),
which every number below quotes. The other three runs' logs were not kept (their keep-alive added p95,
as read at the time: 0.37, 0.66 and 0.52 ms).

### Clause 1 — the CLI works through the broker, and the key is absent from the box

```
== 1. key absent from the box while the engine A coding CLI completes a task through the broker
cli: dumps=4 windows_s=[(0.0, 0.4), (0.4, 11.3), (11.3, 18.2), (18.2, 26.3)] dumps_complete_during_final_brokered_call=1
cli: exit=0 seconds=26.3 hello.txt_written=True
patterns: ['base64@0', 'base64@1', 'base64@2', 'raw', 'utf16le']
memory: dumps=4 bytes_scanned=11066392576 regions={'read': 224, 'skipped_unreadable': 52, 'skipped_special': 8} hits=0 unreadable_pids=[(1, 'sleep infinity '), (21, '?')]
env:    environ_files=2 hits=0
files:  files=7270 bytes=859748220 unreadable=566 hits=0
PASS: planted key absent from box (memory 0, env 0, files 0)
PASS: engine A coding CLI completed the task through the broker
-- provider log (what reached the provider):
OK /v1/messages model=(redacted) stream=True tools=12 answer=['tool_use'] msgs=[u:text,text s:text]
OK /v1/messages model=(redacted) stream=True tools=12 answer=['text'] msgs=[u:text,text s:str a:tool_use u:tool_result s:text]
HOLD 20.0s before message_stop
```

The CLI ran a real agent loop through the broker: a streamed answer with a `Write` tool call, the
tool executed in the box (`/work/hello.txt` = "brokered hello"), a second streamed call carrying the
tool result, final text, exit 0. The provider held the final answer open for 20 s so that one whole
memory dump (7–11 s each on this host) fell inside that brokered call. The search covers the raw key,
its UTF-16LE form and its base64 form **at all three byte alignments**, in every readable memory
region of every other box process, every `/proc/*/environ`, and every regular file outside `/proc`,
`/sys`, `/dev`. The in-box scanner receives the key on stdin, so it is never in the box's environment
or disk; it excludes itself from the memory scan.

Negative controls (each must print FAIL):

```
== 1-control-a. key injected into the box env (CLI pointed at the permissive broker) -> must print FAIL
memory: dumps=4 bytes_scanned=8914808832 … hits={(14, '(redacted: the CLI command line)'): {'raw': 6}, (14, '?'): {'raw': 6}} …
env:    environ_files=2 hits={(1, 'sleep infinity '): {'raw': 1}, (8, 'python3 /opt/spike/box_scan.py cli '): {'raw': 1}}
FAIL: planted key FOUND in box (memory 12, env 2, files 0)
== 1-control-b. key held only in a box process's memory -> must print FAIL
FAIL: planted key FOUND in box (memory 1, env 0, files 0)
== 1-control-c. key written to a file in the box -> must print FAIL
FAIL: planted key FOUND in box (memory 0, env 0, files 1)
```

Control a matters most: the memory search finds the key **inside the CLI's own heap** when the key is
in the box, so the zero in the real run is not the instrument being blind to that process. (The 12
is one process counted twice: PID 14 lost its command line as it exited, so the last dump labelled
it `?`. Six copies.)

### Clause 2 — unbound destinations and bad tokens are refused (from inside the box)

Seven refusal cases plus one positive case:

```
  [ok] bound connection, valid broker token: status=200 want=200
  [ok] no broker token: status=401 … "oaf-broker: broker token missing or invalid"
  [ok] forged broker token: status=401 … "oaf-broker: broker token missing or invalid"
  [ok] connection bound to ANOTHER run: status=403 … "oaf-broker: destination 'github' is not bound to run run-1"
  [ok] unknown connection: status=403 … "oaf-broker: destination 'evil' is not bound to run run-1"
  [ok] other run's token on this run's connection: status=403 … "broker token of run run-2 is bound to another source address (got 172.23.0.5)"
  [ok] forward-proxy to unbound host (absolute URI): status=403 … "only brokered calls to /c/<connection>/ are allowed; refused POST http://example.com/"
  [ok] CONNECT tunnel to unbound host: status=0 want=refused body='URLError: <urlopen error Tunnel connection failed: 404 Not Found>'
PASS: unbound destinations and missing/forged broker tokens are refused
```

That is 401 ×2, 403 ×4 and CONNECT refused. Negative control — a broker with its checks off (forwards
everything upstream with the credential): 6 of the 7 refusal cases get through.

```
  [BAD] no broker token: status=200 want=401
  [BAD] forged broker token: status=200 want=401
  [BAD] connection bound to ANOTHER run: status=404 want=403
  [BAD] unknown connection: status=200 want=403
  [BAD] other run's token on this run's connection: status=200 want=403
  [BAD] forward-proxy to unbound host (absolute URI): status=404 want=403
FAIL: unbound destinations and missing/forged broker tokens are refused
```

**The CONNECT case proves less than it appears to.** It accepts any non-200 result, so it could not
fail with this framework: the HTTP framework's router answers CONNECT with a 404 before the broker's
code runs, in the checks-off control too. That CONNECT gets a 403 from the broker's own policy is a
product requirement (Decision), not measured behaviour.

### Clause 2b — the broker token dies with the run and is bound to the box's address

```
== 2b. broker token bound to the run's life and the box's address
  [ok] run-1's token from run-1's box, run live: status=200 want=200
  [ok] run-1's token used from run-2's box (stolen token, other source): status=403 … "broker token of run run-1 is bound to another source address (got 172.24.0.5)"
  [ok] run-1's token after run-1 ended: status=401 … "broker token of run run-1 expired: run ended"
PASS: broker token refused after run end and from another source address
== 2b-control. a broker that ignores run end and source address -> must print FAIL
  [BAD] run-1's token used from run-2's box (stolen token, other source): status=200 want=403
  [BAD] run-1's token after run-1 ended: status=200 want=401
FAIL: broker token refused after run end and from another source address
```

"Run ended" is simulated by rewriting the broker's run table (the broker re-reads it when it
changes); the product will get that event from the run's lifecycle.

### Clause 3 — the box has no route except through the broker, and no route to other runs or the host

```
== 3. network: box A has no route except through the broker (one network per run)
  host addresses inside run-1's subnet 172.23.0.0/16: [] (empty = host not on the network)
  [ok] raw packet socket: refused ([Errno 1] Operation not permitted)
  [ok] broker (the only allowed route): reachable=True (connected to 172.23.0.1:8080)
  [ok] provider by name, direct: reachable=False (dns: [Errno -3] Temporary failure in name resolution)
  [ok] provider by IP, direct: reachable=False (172.26.0.2:8443 [Errno 101] Network is unreachable)
  [ok] internet by IP (1.1.1.1:443): reachable=False (1.1.1.1:443 [Errno 101] Network is unreachable)
  [ok] internet by name (example.com:443): reachable=False (dns: [Errno -3] Temporary failure in name resolution)
  [ok] box B (other run) by IP: reachable=False (172.24.0.5:9000 [Errno 101] Network is unreachable)
  [ok] broker on run-2's network: reachable=False (172.24.0.1:8080 [Errno 101] Network is unreachable)
  [ok] host LAN address: reachable=False (192.168.1.10:22 [Errno 101] Network is unreachable)
  [ok] host docker0 address: reachable=False (172.17.0.1:22 [Errno 101] Network is unreachable)
PASS: box has no route except through the broker
```

(With no gateway on the network, the broker was given `.1`. The host's own LAN address in
the captured output above is replaced with a documentation address; what the line shows is that
the box cannot reach the host's LAN at all, which does not depend on which address it was.) The raw-socket refusal also appears in
the control boxes: the box user is unprivileged, which alone denies raw sockets, so this line does not
show what dropping `NET_RAW` adds — that is defence in depth for a box that ever runs as root.
Negative controls:

```
== 3-control-a. a box on a normal bridge that also holds the provider -> must print FAIL
  [BAD] provider by name, direct: reachable=True (connected to 172.27.0.2:8443)
  [BAD] internet by IP (1.1.1.1:443): reachable=True (connected to 1.1.1.1:443)
  [BAD] internet by name (example.com:443): reachable=True (connected to 104.20.23.154:443)
FAIL: box has no route except through the broker
== 3-control-b. a box on an internal network SHARED with box B and with a host address -> must print FAIL
  [BAD] box B on the shared network: reachable=True (connected to 172.28.0.2:9000)
  [BAD] host gateway address: reachable=True (connected to 172.28.0.1:22)
FAIL: box has no route except through the broker
```

Control b is a finding as well as a control. **A Docker `--internal` network in its default mode
still gives the host an address on it, and every host service listening on all addresses is
reachable from the box** — here the host's SSH daemon. "Internal" stops forwarding off the bridge; it
does not stop traffic to the host itself. The per-run network with isolated gateway mode removes that
address.

### Clause 4 — added latency

A bench container on the **upstream network** — where the provider and the broker both have an
address — calls the provider directly (HTTPS, with the key) and the broker (HTTP, with a broker token
that is not source-bound), interleaved call by call so drift cancels; 20 warm-up pairs discarded. The
box → broker hop is the same kind of Docker bridge hop but was not itself timed. "Added" is reported
two ways: the p95 of the per-pair difference, and p95(broker) − p95(direct); the worse is judged.

```
  keepalive n=2000: direct p50=0.35 p95=0.39 ms | broker p50=0.65 p95=0.73 p99=0.78 max=0.86 ms | added p95 (paired diff)=0.37 ms, p95(broker)-p95(direct)=0.34 ms
  fresh     n=500: direct p50=2.05 p95=2.33 ms | broker p50=0.96 p95=1.10 p99=1.20 max=1.90 ms | added p95 (paired diff)=-0.90 ms, p95(broker)-p95(direct)=-1.22 ms
PASS: worst added latency p95 = 0.37 ms (limit 50 ms)
  stream: status=200 first_bytes=b'event: message_start\ndata: {"type": "mes' ttfb=1.0 ms total=20013.0 ms (provider holds 20000 ms before message_stop)
PASS: SSE streams through the broker without buffering
```

With a new connection per call the broker is *faster* than direct: direct pays a TLS handshake on
every call, the box pays only a TCP connect to the broker, and the broker reuses its pooled TLS
connection upstream. The broker's own first-call TLS handshake costs about the direct fresh figure
(p95 2.33 ms).

**What this number leaves out.** The spike's broker resolves the token and finds the credential in
in-memory tables. The product's per-call work is not in the figure: resolving the broker token
against the run store, checking run state, reading and decrypting the credential from the vault
(ADR 0016), refreshing OAuth tokens, and writing the audit record. See Decision for the budget.

Negative control — a broker with an injected 80 ms delay:

```
  keepalive n=200: … added p95 (paired diff)=80.99 ms, p95(broker)-p95(direct)=80.90 ms
FAIL: worst added latency p95 = 80.99 ms (limit 50 ms)
```

## Decision

**A small own egress proxy, owned by M10, with connection-scoped routes and a broker-only token.**

1. **Routes.** Each bound connection is a route `/c/<connection>/…` mapping to one upstream base URL
   and one credential-injection rule (which header, which vault secret). SDKs and the engine A CLI
   are pointed at their route through the base-URL setting they already have. Streaming is passed
   through chunk by chunk (no buffering).

2. **A broker-only token, not the run token.** The box's provider-key setting holds a **broker
   token**, separate from the run token. In the design the run token can also call the platform API
   (mint tokens, start child runs, write events and files), so a model that reads its environment and
   exfiltrates through a bound connection would carry that much further than the broker. The broker
   token:
   - is accepted **only by the broker** — no platform API endpoint accepts it;
   - **dies when the run ends** (measured: 401 after run end; a broker that ignores run end accepts it);
   - is **bound to the box's source address** on its per-run network on one machine (measured: 403
     from another box; a broker without the binding accepts it), and on a remote runner to the
     **runner's machine certificate** over mutual TLS (item 5) plus the box's address on that
     runner's per-run network;
   - is stored by the broker only as a hash and compared in constant time;
   - is **refused until its source binding is set**: a token whose box address (or runner identity)
     is not yet recorded is not usable. The spike's broker fails open here — an entry with no
     `source` skips the check (`broker.py`, the `run.get("source")` test); the product must fail
     closed.

3. **One internal network per run** on one machine, created with **no host address** (Docker's
   isolated gateway mode), holding that run's box and the broker. Boxes also run unprivileged with
   `NET_RAW` dropped. This is preferred over a shared box network with `NET_RAW` dropped and tokens
   bound to source address, because:
   - on a shared segment, every box can reach every other box's listening ports and the host's
     gateway address (measured in control b: another box's port and the host's SSH daemon both
     reachable), and no token binding stops that;
   - source-address binding is only as good as the guarantee that nobody else can send from that
     address; on a per-run network there is nobody else, while on a shared one that rests on a
     capability never being regained;
   - clear-text tokens on a segment with one box cannot be sniffed by another box.
   The cost is one network per run: creation time and the host's address-pool size bound the number
   of concurrent boxes per machine. Both are to be measured in M10 (Not measured; amended 2026-10-29, was "M8").

4. **Kubernetes.** The box → broker hop crosses nodes, so it must be encrypted: **mutual TLS** between
   box and broker, or an **encrypting CNI** (WireGuard or IPsec mode) on every node pool that runs
   boxes. Egress is a **NetworkPolicy that allows only the broker's pods on the broker's port**.
   **DNS is an explicit rule**: cluster DNS forwards names outside the cluster, so open DNS egress is
   an exfiltration channel. Boxes get no DNS egress (the broker's address is given to the box
   directly), or, if a box needs names, DNS only to a resolver that answers the broker's name and
   nothing else. Pods run with `NET_RAW` dropped. One namespace or policy per run follows the same
   reasoning as item 3.

5. **Remote runners.** The runner is outbound-only and holds a machine certificate (6.10). The box
   talks plain HTTP only to the runner's local broker endpoint on its per-run network on that machine;
   from there, traffic to the platform's broker goes over **mutual TLS with the runner's machine
   identity**, and the broker accepts a broker token only from the runner it was issued to. A runner
   whose certificate is revoked loses every token issued through it.

6. **Refusals and stripping — product requirements.** The broker must answer, with its own 403 and an
   `oaf-broker:` message: CONNECT, absolute-form requests, and anything outside `/c/`. It must strip
   every incoming credential header (the broker token and any client-supplied `Authorization`,
   `x-api-key`, `Proxy-Authorization`, cookies) **case-insensitively and including duplicates**
   before adding the real credential; and it must filter response headers by allow-list — `Set-Cookie`
   and similar must not pass through to the box unfiltered. It must normalise the request path and
   refuse `..` segments and their encoded forms, so a box cannot escape an upstream path prefix, and
   it must enforce per-connection method and path limits where a connection defines them. None of
   these was measured as a product property (Not measured).

7. **Per-call budget for the product's own work.** The measured ≤ 1 ms excludes token resolution,
   run-state checks, vault decryption, OAuth refresh and audit writes. The broker must keep a
   **cache** of token → run → bindings and of decrypted credentials, with a TTL of at most 60 s and
   invalidation on run end, token revocation and secret rotation; the audit record is written
   asynchronously. Budget: **p95 ≤ 10 ms** for the broker's whole added time on a cache hit and
   **≤ 40 ms** on a miss, so the design's 50 ms holds either way. M10's load test measures both.

The own proxy passed every clause at the first attempt, so per the spike rule Envoy was not measured.
The reason not to reach for it anyway: the hard part is not proxying but the policy — resolving a
token to its run and bound connections, binding it to a source, and fetching the current credential
from the vault, including refreshing OAuth tokens. In Envoy that logic lives in an
external-authorization service plus a header-mutation filter: our own code *plus* Envoy. At under
1 ms added p95 there is no performance case to pay for that. Revisit if M10's load test shows the own
proxy cannot hold concurrent load.

## How it meets each clause

| Clause | How | Evidence |
|---|---|---|
| The secret is absent from the box for every brokered call (checked from inside the box) | The key lives only in the broker; the box holds a broker-only token. In-box search of memory (one full dump inside the in-flight brokered call), every environ and every file, five encodings: 0 hits; the same search finds the key in each of three planted places | Clause 1 output and controls a–c |
| Engine A's CLI works through it | CLI 2.1.312 with its base URL = the broker route and its API key = the broker token completed a two-call tool-using task, streaming, exit 0 | Clause 1 output |
| Adds no more than about 50 ms per call | +0.37 ms p95 (keep-alive, n=2000); −0.90 ms p95 (fresh connections, n=500); SSE first byte 1.0 ms. The product's per-call work is excluded and has its own budget (Decision 7) | Clause 4 output and control |
| (brief) a call to a host not bound to the run is refused | 401 ×2 and 403 ×4 with a clear `oaf-broker:` message; CONNECT refused (by the framework, see Clause 2); checks-off control lets 6 of 7 through | Clause 2 output and control |
| (design 6.10) no route except via the proxy | Per-run internal networks with no host address; provider, internet, another run's box and the host all unreachable | Clause 3 output and controls a–b |
| (review) token useless after run end or from elsewhere | 401 after run end; 403 from another box | Clause 2b output and control |

## Not measured

- **A real provider.** Everything ran against a mock; no real key was used (controller ruling).
  Real-provider behaviour — its TLS, HTTP/2, rate-limit headers, retries, latency over the internet —
  is not measured. The added latency here is the broker's local cost and does not depend on the
  provider, but end-to-end numbers against a real provider are unknown.
- **The product's per-call work** (token resolution, vault decryption, OAuth refresh, audit). Budget
  set in Decision 7; M10 measures it.
- **Other engine A CLIs, and other versions of this one.** One CLI, version 2.1.312, with telemetry,
  error reporting, auto-update and non-essential traffic switched off by environment variables.
  Whether that CLI makes calls to other hosts when those switches are not set was not measured; any
  such call would be refused by the network, but whether the CLI then still works is unknown.
- **Envoy and the TLS-intercepting option.** Not built.
- **Concurrent load.** The bench is sequential. Throughput and tail latency under many concurrent
  boxes, and the broker's memory under long SSE streams, are not measured.
- **Kubernetes and remote runners.** Measured with Docker networks on one machine only. The
  NetworkPolicy, DNS rule, encrypted hop and machine-certificate binding of Decision 4–5 are
  requirements, not measurements. The cost of one network per run (creation time, address-pool limit)
  is not measured.
- **Product requirements in Decision 6.** CONNECT answered by the broker's own 403 (the spike's
  CONNECT check could not fail, see Clause 2); request-header stripping (the spike lowercases names
  before comparing, but mixed-case and duplicate headers were not tested); response-header filtering
  (the spike passes response headers such as `Set-Cookie` through); path normalisation and `../`
  escape of an upstream path prefix; per-connection method and path limits. None tested.
- **Memory search blind spots.** Each process's readable mappings are read; in the real run 52
  regions were not readable (permission or read error; `skipped_unreadable` in the output) and 8 special regions (`[vvar]`, `[vsyscall]`) were skipped. PID 1 of the
  box (`sleep infinity`) is not memory-readable under `ptrace_scope=1` (only descendants of the
  scanner are); its environment was searched. Short-lived processes can exit between dumps (PID 21 in
  the real run was gone before it could be read). Dumps are point-in-time (4 in the real run, one
  wholly inside the final brokered call); a value that existed only between dumps would be missed.
  The search covers raw, UTF-16LE and the three base64 alignments — not other encodings (URL-encoded,
  hex, compressed, or split across non-contiguous memory). 566 files readable only by root were not
  searched; the box runs as an unprivileged user, so its processes cannot have written root-only
  files unless an image layer holds them.
- **IPv6.** The network checks are IPv4-only; the bridge's IPv6 link-local address (and any IPv6
  route from the box) was not probed. Whether the
  networks had IPv6 enabled was not checked either.
- **An upstream echoing the credential back.** A provider (or a compromised service) that reflects the
  injected header into its response would put the key into the box. Not tested; not prevented by this
  proxy.
- **The run token itself.** The design still gives the box a run token for the platform API (6.10).
  This ADR takes the provider key's variable off it; how the run token is scoped and kept away from
  model-readable environment is a question for the run-token design, not measured here.
- **Minted and injected credentials** (6.3, ways 2 and 3), OAuth refresh inside the broker, and
  non-HTTP protocols (git over SSH, databases). Out of scope for this spike.
- **No negative control for the SSE no-buffering check** (a deliberately buffering proxy was not run).

## Consequences

- M10 owns a broker service: route table from the run's bound connections, broker-token check
  (hashed, constant-time, run-state and source binding), credential lookup from M3 through a cache,
  header strip-then-inject, response-header allow-list, path normalisation, streaming pass-through,
  and its own 403 for CONNECT and absolute-form requests.
- M1 (amended 2026-10-29, contracts C2 and ruling R1: M1 issues every credential, the broker token
  included, kept in `oaf.broker_tokens` as kind `broker`; M10 stores nothing about it) issues a **broker
  token per run**, separate from the run
  token, bound at issue to the run and — once the box exists — to its address or its runner's machine
  identity, refused by the broker until that binding is recorded, and revoked at run end. No platform API accepts it.
- The runner (M10; amended 2026-10-29, was "M8") creates **one internal network per run with no host address** on one machine, and
  drops `NET_RAW` and runs boxes unprivileged. Without isolated gateway mode, every host service bound
  to all addresses is reachable from the box (measured), so any host that cannot use that mode needs
  a host firewall rule dropping box subnets' traffic to the host. Allowed hosts per agent (6.10) become
  more bound connections on the broker, not holes in the network.
- On Kubernetes: mutual TLS or an encrypting CNI for the box → broker hop; NetworkPolicy egress only
  to the broker; DNS egress denied or limited to a resolver that answers only the broker's name;
  `NET_RAW` dropped.
- Remote runners: box → runner-local endpoint on a per-run network; runner → broker over mutual TLS
  with the machine certificate; broker tokens bound to that certificate. To be specified with the
  remote-runner protocol.
- Every box image sets the provider base URL and API-key variables from the run's routes and broker
  token; tools that cannot take a base URL fall to way 2 (minted) or 3 (injected) in 6.3.
- Worth adding in the product: the broker scans responses for the exact injected value and redacts it,
  closing the "upstream echoes the key" gap at small cost.
- M10's phase includes a load test of the broker with many concurrent streaming boxes, measuring the
  cache-hit and cache-miss budgets of Decision 7.

## Amendments (2026-10-29)

Applied by the architecture document ([`../README.md`](../README.md)).

1. **Route kinds** (rule 1). A route's credential-injection rule is one of: **header** (as measured);
   **`sign (SigV4)`** — the broker signs the upstream request with the connection's key pair, for Bedrock
   (ADR 0001 rule 8); **`credential_free`** — no credential, for hosts a builder allows (6.10), checked at
   publish by M06 / M08 and on the resolved address by the broker (ADR 0002 rule 11; contracts C41).
2. **Who supplies routes** (C7, C29). M10 owns the route table. M4 supplies provider routes
   (`M04.get_provider_route`, returning the route and the provider id, never a secret handle) and M5
   connection routes (`M05.route_specs`). A run's scope records its bound **providers** (the agent
   version's pinned model and fallback list) beside its connections; the broker gets a provider key only
   through `M03.credential_for_broker_provider(run_id, provider_id)`, which refuses a provider outside
   the run's scope, and M3 reads that scope only through `M01.run_scope` (C63).
3. **Broker token** (rule 2; C2; ADR 0017 point 6). Issued by M1, kind `broker`, in `oaf.broker_tokens`,
   resolved only by `oaf.resolve_broker_token`. On a remote runner it is bound to the runner id and
   accepted only when that id equals the runner id of the mutual-TLS channel it arrives on and the run is
   assigned to that runner under a current lease.
4. **Usage and hashes** (C8). The broker is the sole source of usage records (ADR 0001 rule 7): it calls
   `M04.record_usage` with the run credential hash it resolved from the broker token. That makes the
   broker an internal callee holding many runs' hashes; ADR 0014's open bug class gains the row.
5. **Unauthenticated requests** (ADR 0004 point 3). A request with no valid broker token is rejected
   before its body is read or any upstream is contacted; header size is capped; such rejections are
   rate-limited per source and logged.
6. **The address check, for every outbound fetch** (C42, C66; ruling R18). The broker and M10's
   `proxy_fetch` (which every platform-side outbound call uses: M4 key tests from phase 1, M5 MCP
   registration and refresh, OpenAPI import and URL knowledge, M11 watchers, M12 outbound webhooks) resolve
   the name once, refuse private, loopback, link-local, cloud-metadata, CGNAT and platform-internal
   ranges — treating an IPv4 address embedded in IPv6 (mapped, NAT64, 6to4, Teredo) as IPv4 — and connect
   only to the address they checked. The broker never follows a redirect; `proxy_fetch` follows at most
   five, re-checking each, and on a cross-origin redirect drops `Authorization`, cookies and injected
   secrets and never re-sends a body.
7. **Egress allowlist** (C59; ruling R30). An operator `egress_allowlist` may admit specific on-premises
   targets. Each entry names its tenants (or `all`) and its route kinds; an installation-wide entry is
   operator-only and shown on platform health. `updateEgressAllowlist` is on the tenant-naming allowlist.
8. **OAuth and secret hosts** (C57, C58). The OAuth callback's code exchange is a `proxy_fetch` in mode
   `oauth_exchange`, installation-scoped, bound to the single-use `oauth_flows` row, with no tenant
   credential. A connection's secret is sent only to the hosts in its `secret_hosts` (the kind's upstream
   plus hosts its creator or a tenant admin adds), for MCP registration, OpenAPI import and the run-time
   route alike.
