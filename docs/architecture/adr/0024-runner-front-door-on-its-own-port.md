# ADR 0024: The remote runner's front door is its own port, not a pass-through (M10)

## Status

**Accepted 2026-12-10**, with the MVP deployment decision. It records a **departure from
ADR 0017 point 3**, and it records one risk it cannot close. **No remote runner is implemented; this
ADR exists so the remote-runner ticket inherits the problem instead of rediscovering it.**

## Question

ADR 0023 puts a bundled reverse proxy in front of the browser-facing door of an install. The remote
runner of ADR 0017 reaches the platform over mutual TLS, with the runner's client certificate as its
identity. When one host serves both, where does the runner's connection land, and what terminates
its TLS?

## Design constraints

Section 12 has no line for this question. The lines that bind the answer, each verbatim:

> **Identity on every request.** The runner endpoint (its own hostname, TLS terminated by
> `oaf-runner`'s gateway, TCP pass-through at any load balancer) requires a client certificate that
> chains to the runner CA, takes the **runner id** from its subject, and checks on each request that
> the runner row exists, is live and is not revoked **and that the certificate's fingerprint equals
> the one recorded on that row**

— ADR 0017 point 3. The parenthesis is the part this ADR departs from.

> Runners behind TLS-intercepting proxies, which break mutual TLS; signed assertions (option 4) are
> the fallback if a real user needs it.

— ADR 0017's *What this does not settle*. The risk was already named; what is new is that a bundled proxy is now
in the picture on the platform's side as well.

> **Signed client assertions (JWT) instead of mutual TLS.** Survive TLS-terminating proxies on the
> runner's network, as GitHub's do. Rejected for now only to keep one runner identity mechanism with
> ADR 0019; listed under *What this does not settle*.

— ADR 0017, option 4. Still the stated escape hatch if mutual TLS cannot survive the path.

## Options considered

1. **TCP pass-through at the bundled proxy**, as ADR 0017 point 3's parenthesis assumes. Standard
   Caddy cannot do layer-4 pass-through: it needs a third-party layer-4 plugin compiled into the
   image, which means building and maintaining our own Caddy build. Not chosen.
2. **TLS terminated at the proxy and the client certificate forwarded as a header.** The proxy
   becomes the holder of the runner's identity, and a forged header is then an identity claim. It
   also contradicts ADR 0017 point 3's "checks on each request that the certificate's fingerprint
   equals the one recorded on that row". Not chosen.
3. **The runner gateway listens on its own port and terminates its own mutual TLS; the bundled proxy
   never sees the connection** — chosen.
4. **Signed client assertions instead of mutual TLS** (ADR 0017 option 4). It would make a
   terminating proxy harmless, and it is a change to ADR 0017's identity mechanism, not to this
   question. Deliberately left open.

## Decision

**The runner's door is not proxied. `oaf-runner`'s gateway listens on a port of its own and
terminates its own mutual TLS; the bundled front door of ADR 0023 serves the browser-facing names
only and never carries a runner connection.**

1. **Two DNS names on one host.** The application name, served by the bundled proxy; a runner name,
   reserved now and serving nothing until the remote runner exists. Both are created at deploy time
   because creating the second later would move the browser-facing door.
2. **ADR 0017 point 3's "TCP pass-through at any load balancer" does not describe this install.**
   The departure is here, and it is a departure in the arrangement, not in the identity mechanism:
   the certificate is still presented to, and checked by, `oaf-runner`'s gateway, which is what that
   point actually protects.
3. **The port is the runner gateway's own, not 443.** Nothing in the platform's own network needs it
   to be 443.
4. **The open risk is recorded rather than resolved** (see below). It belongs to the remote runner's
   ticket.

## The risk this ADR does not close

Remote runners are meant to work from on-premises machines behind corporate egress, and such
networks commonly allow outbound **443 and little else**. If the runner door turns out to need 443
on its own name, the ways there are:

- **a second IP address** on the host, so the runner name gets its own 443; or
- **SNI or layer-4 routing** in front of both doors, so one 443 serves two names — which means a
  Caddy build with a layer-4 plugin, or another terminator in front.

**Either option touches the browser-facing door**, which is why this is not a decision the remote
runner's ticket can make alone, and why it is written down before anything is built. A third
possibility is ADR 0017 option 4: signed client assertions, which survive both a terminating proxy
on the runner's network and a terminator on ours.

**This is not decidable now.** It depends on what the first customers' networks actually allow, and
guessing would fix an address layout before there is a runner to test it with.

## How the decision meets each constraint

| Clause | How | Evidence |
|---|---|---|
| The certificate's fingerprint is checked on each request | the gateway terminates its own TLS, so it holds the client certificate | rule 2 |
| One install shape, hosted and third party | both get the same two names and the same ports | ADR 0023 |
| Nothing deployed now is thrown away when the runner arrives | the runner name exists from the first deploy and the browser-facing door does not move | rule 1 |
| ADR 0017 point 3 | departed from, in the arrangement only, and recorded here | this ADR |

## What this does not settle

- **Whether the runner door needs 443**, and therefore whether a second address or SNI routing is
  needed. Owner: the remote-runner ticket (M10, phase 6).
- **Whether mutual TLS survives real corporate egress**, including TLS-intercepting proxies.
  ADR 0017 already names this; option 4 is the escape and is still unexercised.
- **The port number** for the runner gateway. Not chosen here, because nothing listens on it yet.
- **Kubernetes.** An ingress-based install answers this question differently; ADR 0012 owns it.

## Consequences

- **oaf-runner (M10).** The gateway keeps its own listener and its own TLS configuration. It must
  not be put behind the bundled proxy, and its documentation must say so where an operator would
  otherwise reach for one.
- **glue.** The deploy creates two DNS names, not one. The bundled proxy's configuration names only
  the browser-facing site.
- **Documentation.** The operator page on the public address says which name serves what, and that
  the runner name serves nothing yet.
- **No code now.** This ADR adds no service and no setting.
