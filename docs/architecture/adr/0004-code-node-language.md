# ADR 0004 — Code-node sandbox language (M9)

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): the broker's unauthenticated-request handling this ADR requires (point 3) is applied to ADR 0019
> (its *Amendments*, item 5).

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31)**; the separation of point 3 is checked when the
workflow box is built in phase 4. Phase 0, 2026-10-29; revised 2026-10-29 (fix round 1: two containers as the primary
separation, no root start, allowlisted helper channel, process limits from the cgroup; fix round 2:
exact network reach per backend, per-pod PID limit on Kubernetes, untrusted shared volume). Decided on
paper, without a spike. The separation (point 3) is checked when the workflow box is built in phase 4.

## Question

In which language do builders write the workflow **code** node (6.8, Data group: "code (sandboxed,
Phase 0 picks the language)"), and how does that code run — dependencies, limits and isolation — so
that it can never do more than the run's box is allowed to?

Context from the design: every workflow run executes in its own box (6.10), built from platform
images; **one workflow box image contains the step executor, every built-in tool and the code-node
runtime; there is no separate code-node image** (6.8). The box has resource limits, no host access,
and an egress allowlist enforced by the egress proxy (6.10, ADR 0019). Code nodes run once per item
by default, or once for all items (6.8). The box talks to the platform only through the public API
with the run's token; brokered credentials need the run's broker token (ADR 0019).

## Must satisfy

From design section 12, verbatim:

> Runs inside the box; no access beyond the box's own policy

## Options considered

| Option | What users expect | Isolation inside the box | Packages | Image cost | Licence |
|---|---|---|---|---|---|
| **A. Python (CPython) in a subprocess** | The language of the platform, of data work and of most AI tooling; what this platform's first users (section 1: AInvirion's own factory and fleet, Python shops) write | Separate process, separate user, OS limits | Full ecosystem; curated set in the image | None extra — the image already has Python for the step executor | PSF |
| **B. JavaScript on Deno** | Familiar JavaScript syntax | Deno's permission flags add a second layer (no net, no fs by default) | npm via Deno; would need the same curation | Adds a second runtime to the one image | MIT |
| **C. JavaScript on QuickJS** | Same, but no Node APIs and no packages | Interpreter-level: no I/O unless granted | Effectively none | Small | MIT |
| **D. Python on Pyodide (WebAssembly)** | Python, with surprises (some packages unavailable, slow start) | WebAssembly sandbox | Pyodide-built packages only | Large | MPL-2.0 |
| **E. RestrictedPython in the executor's process** | "Python, except much of it does not work" | Language-level restrictions with a history of bypasses; shares the executor's memory and token | Few | None | ZPL-2.1 |

The box is already the security boundary the clause names, so a second sandbox (B's permissions, C, D,
E) buys defence in depth at the cost of the language users expect or of image size. What must not
happen is the code node seeing what the **step executor** holds inside the same box: the run token
and the broker token. That is solved by process and user separation (A), not by a language sandbox.
E is rejected: it runs untrusted code in the executor's own process. D is rejected on package
availability and start-up time per item. B and C are good second languages; neither is the first one
this platform's builders expect.

## Decision

**Python 3.12 (the platform's version), run by CPython in a second container of the run's box, under
its own non-root user, with no tokens — so no network on Docker, and on Kubernetes only an
unauthenticated route to the broker, which refuses it.**

1. **The contract a builder sees.** One function: `def run(item: dict) -> dict | list[dict] | None`
   for "once per item", or `def run(items: list[dict]) -> list[dict]` for "once for all items".
   Input and output are JSON-compatible values; files are references (6.8), read and written through
   a small `oaf` helper module (point 4), never M18 directly. `print` goes to the node's log. Errors
   become the node's error with the traceback in the log, handled by its on-error choice (6.8). The
   node's help text says plainly that **code nodes cannot reach other services** and points to the HTTP
   request and tool nodes — a deliberate narrowing of what 6.8 lists, not an oversight.
2. **Where it runs.** In the run's box, always. A workflow box is **two containers from the one
   workflow box image** (6.8: no separate code-node image), started together by M10 with different
   entry points: the **executor container** (step executor and built-in tools) and the **code
   container** (the code runner). They share **one scratch volume** for item and file exchange. **On
   Docker** (including remote runners) the code container runs with **`--network none`**: the channel
   to the executor is a Unix socket on the shared volume (point 4), so it needs no network at all. **On
   Kubernetes** the two are containers of one pod and therefore share the pod's network namespace;
   that is accepted, with the reach stated exactly in point 3. Nothing else is shared: separate filesystems, separate process namespaces (Kubernetes' `shareProcessNamespace` stays
   off), separate environments. The code runner starts a fresh Python subprocess per invocation (per
   item, or once for the list).
3. **Separation from the step executor — the primary mechanism.** Each container runs as its **own
   fixed non-root user** (different UIDs), set in the image and in the box spec; **neither ever starts
   as root**, so no privilege drop is needed. Privileges stay dropped because both containers run with
   `no_new_privs` (Docker `--security-opt no-new-privileges`; Kubernetes
   `allowPrivilegeEscalation: false`), an **empty capability set** (`--cap-drop ALL`;
   `capabilities: drop: [ALL]`), `runAsNonRoot`, a read-only root filesystem and the runtime's default
   seccomp profile — which is Kubernetes' **restricted** Pod Security Standard and works the same on
   Docker and on remote runners. The run token and the broker token exist **only in the executor
   container** (its environment or its own filesystem, never the shared volume). The code container
   cannot read them: different mount namespace, different process namespace, different user. Without
   the broker token every request to the egress proxy is refused (ADR 0019 measured a missing or forged
   broker token as 401). So the code container's network reach is exactly: **on Docker, none**; **on
   Kubernetes, loopback inside the pod plus an unauthenticated route to the broker**, which answers
   401. That leaves two things to defend, and they are named as attack surface: (i) **the broker's
   handling of unauthenticated requests** — it must reject a request with no valid broker token before
   reading its body or contacting any upstream, cap header size, rate-limit such rejections per source
   and log them (an ADR 0019 requirement this ADR adds); (ii) **loopback** — nothing in the executor
   container, the step executor or a built-in tool may listen on any port, loopback included (point 4
   already forbids the executor's channel from being one). Calling a service is what tool nodes and the
   HTTP request node are for, and those go through the broker with the executor's token.
4. **The channel between them, and the `oaf` helper.** The **executor listens on nothing the code
   container can reach** — no TCP port (a shared network namespace would expose one) and no socket on
   the shared volume. Instead the **code runner** creates a Unix socket on the shared volume and the
   executor connects to it as a client. Over that one connection the executor sends work (code and
   items) and receives results, and the code receives answers to `oaf` helper requests. The executor
   treats every message from the code side as untrusted and accepts only an **allowlist**: read a file
   reference belonging to this run, write a new file for this run's output — each with a size cap — and
   return a result or an error. Anything else closes the invocation with an error. User code can
   tamper with the code runner (same user), but the code runner holds nothing secret and can only ask
   for what the allowlist permits. **Everything on the shared volume is untrusted to the executor**,
   which the code user can write: before connecting, the executor checks the socket path is a socket
   owned by the code UID and not a symlink; every file it reads there is opened without following
   symlinks (`openat2` with `RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS`, or `O_NOFOLLOW` per component),
   resolved beneath the volume root (no `..`, no absolute paths), must be a regular file with one link,
   and is read up to the size cap only.
5. **Limits.** The box's own limits (CPU, memory, disk, run time — 6.10) are the ceiling and are never
   raised by a node; the code container gets its share as its **own cgroup limits** (memory, CPU and a
   **process-count limit from the cgroup**: Docker `--pids-limit`, cgroup `pids.max`). **On Kubernetes
   there is no per-container PID limit** in the pod spec as far as we know: the kubelet's limit is per
   pod, so a fork bomb in the code container can exhaust the pod's PIDs and starve the executor.
   **Chosen: accept that as a run failure.** The executor's spawning and reporting paths treat "cannot
   create a process or thread" as fatal for the run and report it, if they can, as *failed: process
   limit reached in a code node*; if the executor cannot report at all, the box's loss is detected and
   the run failed by the lost-box rules of 6.10, with the same reason where the code runner's last
   message allows. The damage stays inside one run's pod. This is **unmeasured**; phase 4 runs a fork
   bomb in the code container on both backends and checks the reason the run shows. `RLIMIT_NPROC` is **not** used: it counts processes per UID across the
   whole host, so on a shared host it would couple one tenant's box to another's. Inside the cgroup,
   each invocation gets per-process limits that do not have that problem — a wall-clock timeout (a node
   setting with a tenant default and an installation maximum), `RLIMIT_AS`, `RLIMIT_CPU`,
   `RLIMIT_FSIZE` — a private temporary directory removed afterwards, and the 10 MB output rule of 6.8
   (larger output must be written as a file reference). A limit hit is a node error that names the
   limit.
6. **Dependencies.** No package installation at run time — the box's egress policy would not allow
   it, and it would make runs slow and unrepeatable. The workflow image ships the standard library plus
   a **curated, pinned set** of common pure-data packages (candidates: date handling, a YAML parser,
   a CSV/Excel reader; final list in phase 4), listed in the node's help. The set is part of the image
   version, so a published workflow pinned to an image version (6.15) keeps the same packages.
7. **JavaScript later, as an addition.** If builders need it, JavaScript is added
   to the same image under the same contract and the same code runner (Deno is the candidate because
   its permissions default to none). It does not replace Python and it is not in phase 4.

## How the decision meets each clause

- **"Runs inside the box."** The code runner is part of the one workflow box image, and nothing in
  the platform evaluates code-node source (6.5's rule for extension code applies to it too). The
  orchestrator only stores and forwards the source to the box.
- **"No access beyond the box's own policy."** Everything the code container can reach is a subset
  of what the box can reach: its own filesystem plus the shared scratch volume (no token files), no
  network on Docker and on Kubernetes only loopback and the broker's 401 (point 3), the executor only
  through the allowlisted channel (point 4), and cgroup limits that are a share of the box's (point 5).
  It runs non-root with no capabilities and `no_new_privs` (point 3), so it cannot raise itself. No
  mechanism in this ADR grants anything the box lacks; the box's own policy (6.10, ADR 0019) remains
  the wall even if point 3 were bypassed.

## What this does not settle

- **Fallbacks, if two containers per box prove impossible on some backend.** (a) **Docker only:** start
  one container as root and drop to two users at start; this needs `setuid`/`setgid` at start and is
  not available under Kubernetes' restricted standard, so it is at most a Docker-only option. (b) **One
  user:** the executor sets `PR_SET_DUMPABLE=0` (so the code process, same UID, cannot ptrace it or
  read its `/proc/<pid>/mem` and `environ`), and the tokens are never in any process environment —
  passed to the executor on a file descriptor at start and held only in its memory. **Under (b) the
  "no reach beyond the broker's 401" claim rests on those two measures alone**, not on a user or namespace boundary; adopting
  it reopens this ADR.
- **Two containers per box is a change to M10's box shape.** ADR 0019's spike ran one container per
  box; the runner backends (Docker, Kubernetes, remote) must start the pair with the volume shared
  (and, on Docker, the code container on `--network none`), and tear both down together. Checked when the workflow box is built.
- **Code nodes that need a connection.** A node-scoped broker token (the code node may use only the
  connections it declares) needs ADR 0019's token model to scope below the run. Not in phase 4.
- The curated package list and its update policy.
- Whether a per-item subprocess is fast enough for large item lists, or the code runner reuses a warm
  interpreter per node invocation; measured in phase 4. Reuse must not carry state between items of
  different nodes.
- Editor support in the UI (completion, type hints for `item`) — M8's canvas screens.

## Consequences

- **`oaf-box`:** gains the code runner, the `oaf` helper module, the allowlisted channel and the
  curated packages; the one workflow image has two entry points (executor, code runner) and two fixed
  non-root users.
- **`oaf-orchestrator` (M9):** stores code as part of the frozen workflow version and passes it to the
  step executor; it never runs it.
- **`oaf-runner` (M10):** a workflow box is a pair of containers sharing a scratch volume (and, on
  Kubernetes, the pod's network namespace; on Docker the code container has `--network none`), both
  under the restricted profile of point 3, each with its own cgroup limits; only the executor
  container receives tokens. The broker (ADR 0019) gains the unauthenticated-request handling of
  point 3.
- **`oaf-ui`:** a Python code editor with the contract's template and the package list in its help.
- Builders get plain Python; anyone expecting `pip install` in a node is told why not and pointed at
  the curated list.
