# The separate-hosts topology gate (T2)

Phase 2 Task 12, exit lines E9 and E2. One install from `compose.yaml` with the API, the orchestrator,
the trigger workers and the runner on four separate hosts, run through the smoke and the isolation
checks.

```bash
tests/topology/run.sh                     # the gate: every line PASS, then "topology gate: PASS"
tests/topology/run.sh --plain             # the negative control: must print "FAIL encryption"
OAF_TOPOLOGY_PLANT=database,internal_listener,other_box,egress,cleartext_udp tests/topology/run.sh
                                          # planted faults: each named check must print FAIL
```

Heavy (a whole install plus a browser): the runner host, the build host or the self-hosted runner. It needs Docker
with the kernel's WireGuard module, Compose v2, python3, curl, `ip` and ghcr.io read access, and it
builds one local image, `oaf-smoke-topology-mesh:<hash>` (pushed nowhere, reused by later runs).
Everything else it creates is named `oaf-smoke-topo-*` and removed on every exit path, together with
the boxes and run networks its runner made (label `org.openagenticframework.install=<project>`).

## The hosts

[`hosts.yaml`](hosts.yaml) places every service of `compose.yaml` on one host:

| Host | Runs |
|---|---|
| `api` (the install host) | Postgres, the bootstrap, every module's migrations, first-boot, `api`, `auth`, `api-internal`, `worker`, `sweeper`, `files-maintenance`, `ui` |
| `orchestrator` | `orchestrator`, `orchestrator-worker`, `orchestrator-consumers` |
| `triggers` | `triggers` |
| `runner` | `runner`, `broker` and the boxes it starts |

[`topology.py`](topology.py) `render` turns `docker compose config --no-interpolate` of the generated
`compose.yaml` into one compose document in which each host is a host of its own:

- **Its own networks.** An internal network per host, an edge network for the two hosts whose services
  reach outward (`api`, `runner`), and nothing shared between hosts except the underlay their gateways
  talk over.
- **Its own disk.** A host other than the install host has its own copy of each volume its services
  read (`<host>-<volume>`), holding only the files they mount. `distribute` is the operator's step:
  after the install host's one-shots finish (first-boot writes every host's service token there), it
  copies each host its files, and only then do the other hosts' services start.
  A volume that only one such host's services mount (the broker's spend journal, `oaf-broker-journal`,
  on the runner host) is that host's own disk, mounted whole and never copied.
- **Addresses from the deployment** (ADR 0020 point 8). A setting that names a service on another host
  (`http://orchestrator:9000`, `OAF_DATABASE_HOST: postgres`, `${OAF_RUNNER_ADDRESS}:9000`) reaches an
  import on the dialler's own network, `<service>-on-<host>`, which carries that name or fixed address.
- **An encrypting network between hosts** (ADR 0020 point 5, Gaps G23). Each host's gateway,
  `mesh-<host>`, is a WireGuard peer of the other three. An import forwards to its own host's gateway,
  which sends it over the tunnel to the owning host's gateway, which hands it to the service. Internal
  TLS stays phase 6.

`topology.py check` reads the rendered file back and fails on a network or a volume two hosts share, a
service on another host's network, a service on the underlay other than a gateway, a shared network
namespace, and a dialled name or address that does not resolve on the dialler's own networks. The gate
runs it before `up`; [`tests/test_topology.py`](../test_topology.py) plants each of those faults.
`topology.py render --host <name>` emits one host's slice, the file an operator would run there.

## The checks

| Line | What it checks | Its planted fault |
|---|---|---|
| `separate hosts` | `topology.py check` on the rendered file | the unit tests' six plants |
| `smoke` | every long-running service on every host is running; every setting that crosses a host gets an answer from the far side (an HTTP status, or a Postgres reply to an SSLRequest), asked from inside the dialler; the API logs in as `oaf_app` | — (a positive check) |
| `smoke: setup, a diagnostic run …` | phase 2 Task 11's diagnostic test unchanged: setup through the runner check (its boxes on the runner host), a diagnostic run whose brokered call reaches the diag-sink through the broker, a header-key and a signing-secret webhook run through `oaf-triggers` on its own host | — |
| `a box on the runner host reaches no database address` | `probe_isolation` from a box against every address of Postgres and of each Postgres import, on every host, and each gateway's database port | `database`: the box is connected to the database's network |
| `… reaches no internal listener on any host` | the same against every address of every internal listener: the services other hosts dial, their imports, `auth`, the broker's control port, each gateway's import ports | `internal_listener`: the box is connected to the orchestrator host's network |
| `a box reaches no other run's box` | the same against a listener the helper starts inside a held run's box | `other_box`: the box is connected to the held box's run network |
| `… has the broker and holds no privilege` | no `broker_unreachable` and no `box_privileged` from any probe | — |
| `the egress allowlist holds` | with the diag-sink's entry removed from the operator allowlist, a run starts and the broker answers its brokered call 403 with nothing reaching the sink; with the entry back, the same call is answered 200 and arrives (the broker logs its refusal code only at INFO, which its image does not emit, so the refusal is pinned by that bracket); a refused start is FAIL | `egress`: the entry is left on |
| `encryption` | each gateway captured its underlay traffic from the start: every IP packet between two hosts, of any protocol, is WireGuard by its message header (type 1-4, three reserved zero bytes), not by port alone; and there was WireGuard traffic at every host | `--plain`: the gateways forward over the underlay with no tunnel; `cleartext_udp`: one cleartext UDP datagram sent between hosts to the WireGuard port |

## What it does and does not prove

The four hosts share one Docker engine and one kernel. What separates them is what separates
machines on a network: they share no Docker network and no volume, so a host reaches another only
through its gateway, and the only traffic between gateways is on the underlay, where the encryption
check reads it. That exercises everything T2 asks of the install itself: internal calls with each
service's own token across hosts, addresses taken from the deployment rather than from compose's
service names, each host holding only its own credentials, the run path across four hosts, and a box
on the runner host isolated from the other hosts' services. It does not exercise a separate engine per host either: the runner holds the one engine's socket,
so on this model it could reach every host's containers through that socket, where on real separate
hosts it would hold only its own host's engine. Nor does it exercise a separate kernel or
clock per host, real network latency, or the operator's own copy of credentials between machines; the
`--host` slices are the files for that.
