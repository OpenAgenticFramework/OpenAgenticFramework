# ADR 0023: A bundled HTTPS front door, behind a compose profile

## Status

**Accepted 2026-12-10.** It reverses the guidance in `docs/operations/install.md`, which told every
operator to terminate HTTPS at a proxy of their own. The reversal was accepted on the day with the
MVP deployment decision; the install shape is one shape, compose plus this front door.

## Question

An install is reached over plain HTTP on `${OAF_UI_PORT}` and `${OAF_API_PORT}` today, and the
documentation tells the operator to put their own reverse proxy in front for HTTPS. The requirement
recorded on 2026-12-10 is that whatever is deployed now must be upgradeable in place, and that any
other company deploying the MVP gets the same experience, HTTPS included.

So: does the platform ship the thing that terminates TLS and obtains certificates, or does it keep
describing one the operator supplies? And if it ships one, how does it do so without changing the
default install, which the quickstart, the topology check and six documents all describe?

## Design constraints

Section 12 has no line for this question. The lines that bind the answer, each verbatim:

> The default HTTP ports are reachable on every host interface. Use a trusted network for first
> setup. For a reverse proxy on the same host, bind the ports to loopback, terminate HTTPS at the
> proxy, and configure the runner probe port described below.

— `docs/operations/install.md`, the paragraph this ADR reverses.

> `compose.yaml` is generated from `release.yaml` and is the only file Compose needs. Do not edit
> it; choose settings from the shell instead.

— `docs/operations/install.md`. It constrains *how* a proxy can be configured, not whether.

> PUBLISHERS = ("api", "ui")

— `scripts/check_topology.py`. Rule 1 fails **both ways**: a service other than those two
publishing a host port fails it, and `api` or `ui` *not* publishing fails it as well. The same
sentence is asserted in `docs/SPEC.md`, `docs/how-it-works.md`, `docs/development.md` and
`docs/operations/services.md`.

> | **One machine, `docker compose up`** | the default; phase 0's exit check runs it |
> `compose.yaml` generated from `release.yaml` and drift-checked (ADR 0021). …

— `docs/architecture/README.md`. The default topology is a product promise, not a development
convenience.

## Options considered

1. **Keep the bring-your-own-proxy guidance.** No code. Every operator invents certificate issue
   and renewal, which is the step that expires unnoticed, and the hosted install would be
   configured differently from a customer's — the shape this milestone exists to avoid. Not chosen.
2. **Nginx or Traefik as a bundled service.** Nginx needs a separate ACME client, a renewal timer
   and a reload hook, which is three moving parts in the generated file and a cron entry outside it.
   Traefik's Docker provider reads the container engine socket, which only `runner` may hold
   (`check_topology.py` rule 2); configured from a file instead it is Caddy with more YAML. Not
   chosen.
3. **Caddy 2, bundled as a compose service behind a new `tls` profile** — chosen. Apache-2.0, one
   static binary, obtains and renews Let's Encrypt certificates itself with no timer and no reload
   hook, and signs with its own internal CA when the site is `localhost`. Its licence is compatible
   with the platform's Apache-2.0 and it is invoked as a separate program over HTTP, so nothing is
   linked or vendored.
4. **TLS inside `oaf-api` and `oaf-ui`.** Two certificate stores, two ACME clients, and the UI
   image is a static server. Not chosen.

## Decision

**Caddy 2 is bundled as the compose service `caddy`, under a new `tls` profile, pinned by digest in
`release.yaml` as a third-party image; a plain `docker compose up -d` starts no proxy and the
default install is byte-identical to what it was.**

1. **A profile, not a default.** `caddy` carries `profiles: [tls]`. `docker compose --profile tls
   up -d` starts it. The reason is not taste: `scripts/check_topology.py` asserts its three rules
   against resolved `docker compose config` output, which **omits a profile that is not enabled**,
   so a profiled publisher never reaches rule 1. The precedent is `triggers-smtp`, which has
   published host port 25 under `profiles: [inbound-email]` since oaf-triggers#38.
2. **The topology invariant is deliberately NOT amended.** Rule 1, its violation and refusal
   controls, and the four documents that state "only `api` and `ui` publish a port" keep their
   meaning for the default install. Amending a security invariant, its gate and six documents for an
   additive, opt-in feature was the alternative, and it is not worth it. What the documents must now
   say is *in the default install* — a wording fix, not a change of rule.
3. **Ports 80 and 443, on every address, with no bind variable.** `${OAF_HTTP_PORT:-80}:80` and
   `${OAF_HTTPS_PORT:-443}:443`. The proxy is the listener the install is reached through, so
   binding it to loopback would leave no way in; and its 443 is the port the isolation check can be
   pointed at once `api` and `ui` are on loopback behind it.
4. **The certificate is Caddy's business.** With `OAF_PUBLIC_DOMAIN` set to a publicly resolvable
   name, Caddy obtains and renews a certificate over ACME **HTTP-01**, which needs host port 80
   reachable from the internet. Its store is a named volume (`oaf-caddy:/data`), so a restart does
   not ask the CA again.
5. **With no domain configured the site is `localhost` and Caddy signs it with its own internal
   CA.** A local `tls` install therefore serves HTTPS rather than looping on a certificate it can
   never be issued. The fallback is the literal `localhost` and **not the empty string**: an empty
   site address is not a configuration Caddy will load, so an empty default would turn a missing
   setting into a container that does not start — the failure the fallback exists to prevent.
6. **HTTP-01 cannot issue a public certificate on a private network, and the documentation says so
   plainly.** DNS-01 would, and needs a provider plugin compiled into the image, per provider. Out
   of scope.
7. **One public name serves both doors.** Caddy sends `/v1/*`, `/healthz` and `/readyz` to `api` and
   everything else to `ui`, so the browser calls the API same-origin. The catch-all is last,
   because a Caddyfile matches in the order written.
8. **The configuration is written by the service at start, not shipped beside `compose.yaml`.**
   `compose.yaml` is the only file an install needs, and the generator emits no multi-line scalar —
   `tests/test_release_manifest.py` fails on a block scalar, on any backslash, and on a quoted
   scalar continued across a line break, so neither a `configs:` entry with a Caddyfile in it nor an
   escaped one-liner can be emitted. The service's `command` therefore writes the file with one
   `echo` per line and then `exec`s `caddy run`. Each line of the configuration is legible in
   `compose.yaml`, which is the property that mattered.
9. **The image is pinned by digest with `kernel: none`**, as `postgres` and `runner-check` are, so
   the dependents check skips it and `propose_release.py` never proposes it: a version change here
   is a deliberate edit.
10. **Nothing about the runner's own door is decided here.** See ADR 0024.

## How the decision meets each constraint

| Clause | How | Evidence |
|---|---|---|
| HTTPS with certificates obtained and renewed automatically | Caddy's own ACME client; no timer, no reload hook | rule 4 |
| The default install does not change | the service is under a profile and is emitted only when `release.yaml` pins the piece | `tests/test_caddy_service.py`; `tests/test_release_manifest.py`'s minimal-manifest port rule, which counts every `ports:` key without excluding a profiled service |
| Rule 1 and its controls keep working | the checker reads resolved `docker compose config`, which omits an inactive profile | `scripts/check_topology.py`; the `triggers-smtp` precedent, verified 2026-12-10 |
| One upgrade path | the proxy is one more service in the generated file, so `docs/operations/upgrade-rollback.md` covers it unchanged | design — not measured |
| `compose.yaml` stays the only file an install needs | the configuration is written at start from the `command` | rule 8 |
| A local install still works | `localhost` plus the internal CA | rule 5; `caddy validate` run against the generated configuration, 2026-12-10 |

## What this does not settle

- **A public certificate on a private network.** HTTP-01 cannot do it. DNS-01 is out of scope.
- **Whether the probe port for the isolation check can be made to follow the profile.** It cannot be
  derived in the generated file: `compose.yaml` is one static render and the generator cannot know
  which profiles `docker compose up` was given, so an operator who moves `api` and `ui` to loopback
  behind the proxy names `OAF_RUNNER_CHECK_HOST_PORTS` themselves. Recorded in
  `docs/operations/install.md`.
- **Rate limiting behind the proxy.** Two limiters in `oaf-api` key on the client address and
  collapse to one bucket when the proxy is the only peer. The fix is an opt-in trusted-proxy setting
  in `oaf-api`, in this milestone, and it is not this ADR's.
- **High availability.** One host, one proxy, one certificate store.
- **Kubernetes and the Helm chart** of ADR 0012. Deferred, not cancelled; a chart would terminate
  TLS at an ingress rather than at this service.

## Consequences

- **glue.** `scripts/gen_compose.py` gains `_service_caddy` and the `tls` profile; `release.yaml`
  gains the `caddy` piece; `compose.yaml` is regenerated. `scripts/source_release.py` counts `caddy`
  as third-party, so a release built from source keeps the front door. `tests/topology/hosts.yaml`
  places it on the api host and `tests/topology/run.sh` runs the gate with the profile and two more
  free host ports.
- **Documentation.** `docs/operations/install.md`'s "terminate HTTPS at the proxy" paragraph becomes
  the advanced path; the bundled profile is the default advice. `docs/operations/services.md`'s
  "only `api` and `ui` publish a port" becomes a statement about the default install and names the
  two profiles that add a publisher. `docs/operations/production-readiness.md` gains the
  certificate.
- **oaf-api.** One change, the trusted-proxy setting, tracked on its own.
- **Operational cost.** One more container (a few MB of memory), one named volume, and port 80
  reachable from the internet for as long as a public certificate is wanted.
