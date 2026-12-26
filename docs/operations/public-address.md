# Reach it at a real address over HTTPS

This page is for an operator who is putting the install on the public internet at a name such as
`app.example.com`, with a certificate browsers trust. It assumes you have already read
[Install](install.md). It uses one install shape: the same `compose.yaml`, with one extra profile.

## The short version

1. Point a DNS A (and, if you have IPv6, AAAA) record for the name at this host.
2. Open host ports **80** and **443** to the internet. Port 80 is needed even though you serve
   HTTPS: the certificate is obtained over it.
3. Write a `.env` file beside `compose.yaml` that names the `https://` origin, **before the first
   start** (next section).
4. Start with the profile: `docker compose --profile tls up -d`.

## Set the `https://` origin by hand, before setup

**This is the step that costs you your sign-in if it is skipped.**

- Before setup, the environment settings (`OAF_UI_ORIGIN`, `OAF_ALLOWED_ORIGINS`,
  `OAF_API_PUBLIC_ORIGIN`, `OAF_API_BASE_URL`) are the answer.
- When the first administrator is created, the API **writes the origin pair to the database**. From
  then on **the database wins** and the environment no longer decides.
- The scheme is **never** worked out from the request. `X-Forwarded-Proto` and the scheme the
  request arrived on are not consulted. The proxy being on HTTPS does not make the install believe
  it is.

So an install first set up with `http://` origins behind an HTTPS proxy records `http://` origins.
The result is a sign-in that appears to work and silently never persists, because the session
cookie is issued for an origin the browser is not on. Nothing names the cause.

If you have already created the first administrator with the wrong origins, the environment alone will
not fix it. Correct `.env`, then record the new address with `oaf-admin set-origins`, as in
[Restore onto a different address](backup-restore.md#restore-onto-a-different-address).

## Worked example: `app.openagenticframework.com`

Nothing in any URL below carries a port number, because the proxy answers on 443 and the browser
needs none. Create `.env` beside `compose.yaml`:

```bash
# The name browsers use. The proxy gets and renews a certificate for it.
OAF_PUBLIC_DOMAIN=app.openagenticframework.com

# Origins, with the https scheme, set by hand. Recorded at first-admin creation; see above.
OAF_UI_ORIGIN=https://app.openagenticframework.com
OAF_ALLOWED_ORIGINS=["https://app.openagenticframework.com"]
OAF_API_BASE_URL=https://app.openagenticframework.com
OAF_API_PUBLIC_ORIGIN=https://app.openagenticframework.com

# Only the proxy is reachable from outside: the UI and the API stay on loopback.
OAF_API_BIND_ADDR=127.0.0.1
OAF_UI_BIND_ADDR=127.0.0.1

# A loopback UI leaves the default probe port unreachable, and setup step 6 cannot pass. The
# proxy's 443 has no bind variable, so it is reachable at the runner's gateway.
OAF_RUNNER_CHECK_HOST_PORTS='[443]'
```

Then:

```bash
docker compose --profile tls up -d
```

The UI and the API share the one name. The proxy sends `/v1/*`, `/healthz` and `/readyz` to the API
and everything else to the UI, so `OAF_API_BASE_URL` is the same address as the UI. Check it:

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://app.openagenticframework.com/readyz   # 200
```

Why `OAF_RUNNER_CHECK_HOST_PORTS`: setup's isolation check proves a box cannot reach a port on this
host, so it needs a port this host listens on at every address. Binding the UI to loopback removes
the default one. See [Check the runner](runner-check.md).

Leave the two bind settings out only if you accept plain-HTTP ports 8080 and 8000 being reachable
from outside too. Inbound email (`OAF_SMTP_BIND_ADDR`) is independent of both and keeps its own
address.

## What the proxy settings are

| Setting | Default | Meaning |
|---|---|---|
| `OAF_PUBLIC_DOMAIN` | `localhost` | The name the certificate is for. |
| `OAF_HTTP_PORT`, `OAF_HTTPS_PORT` | `80`, `443` | The host ports the proxy publishes. |
| `OAF_API_BIND_ADDR`, `OAF_UI_BIND_ADDR`, `OAF_SMTP_BIND_ADDR` | `OAF_BIND_ADDR`, then `0.0.0.0` | The host address each port is published on ([Settings](install.md#settings)). |
| `OAF_TRUSTED_PROXIES` | empty | See below. |

The certificate is stored in a named volume, so it survives a restart and is renewed by the proxy
itself, with no timer to run. The certificate authority connects to port 80 on the internet, so if
you change `OAF_HTTP_PORT` something in front of this host must still forward public port 80 to it.

## A public certificate needs a public host

The certificate is obtained over ACME HTTP-01: the authority connects to **port 80 of the name you
set, from the internet**. That cannot work when:

- the host is on a private network or behind a NAT with no forward for port 80;
- the name does not resolve publicly, or resolves to another machine;
- a firewall or your provider blocks port 80.

On a private network the proxy cannot get a public certificate, and nothing in this install can
change that. Instead, **leave `OAF_PUBLIC_DOMAIN` unset**. The proxy then serves `localhost` with its
own internal certificate authority, so you get HTTPS with no public name. Browsers will warn until
they trust that authority; for anything beyond a trial, bring your own proxy and certificate (below).

## Bring your own proxy

If you already run a proxy (nginx, a cloud load balancer, Traefik), use that instead of the `tls`
profile. Bind the UI and the API to loopback (`OAF_API_BIND_ADDR`, `OAF_UI_BIND_ADDR`), terminate
HTTPS in your proxy, send `/v1/*`, `/healthz` and `/readyz` to the API and the rest to the UI, set
the origins as above, and **set `OAF_TRUSTED_PROXIES`**.

### `OAF_TRUSTED_PROXIES`

A comma-separated list of CIDR ranges, empty by default, for example
`OAF_TRUSTED_PROXIES=172.28.1.0/24,10.0.0.5/32`.

- **Empty:** the API never reads `X-Forwarded-For` at all. Every request is counted under the address
  of whatever connected to it.
- **Set:** only when the connection's peer is inside one of the ranges is the header used. The chain
  is read right to left, skipping trusted hops, and the first untrusted address is the client.
- **A range that does not parse refuses the start.** It is never silently dropped.

**The failure to avoid.** Put a proxy in front and leave this empty, and every request reaches the API
from the proxy's one address. The limit of 60 requests a minute for unauthenticated requests is then
applied to **the whole install at once**, and it is shared with the two credential-less signed-link
routes. One user downloading 60 files in a minute then locks out every sign-in page and the
first-admin setup flow, intermittently, and the error does not name the cause. The bundled `tls`
proxy sits on the install's own network, so give it that range (the `edge` network, `172.28.1.0/24`
unless you changed `OAF_EDGE_SUBNET`). Check the range with
`docker network inspect <project>_edge`.

## Limits on one run

The runner takes five ceilings on what one agent run may use. They are upper bounds on a request, not
reservations:

| Setting | Default |
|---|---|
| `OAF_BOX_MAX_CPU` | `4` |
| `OAF_BOX_MAX_MEMORY_MB` | `8192` |
| `OAF_BOX_MAX_DISK_MB` | `20480` |
| `OAF_BOX_MAX_RUN_TIME_S` | `604800` |
| `OAF_BOX_MAX_WORKSPACE_MB` | `2048` |

Lower them on a small host.

## Before you tell anyone it is live

[Production readiness](production-readiness.md) lists what to verify: the certificate, the backup
schedule, `OAF_TRUSTED_PROXIES`, and what you must tell a customer of this install.
