# Check the runner

The **runner** starts every agent run in a sealed box: a container of its own, on a network of its
own, with no provider key inside it. Beside it, the **broker** adds the provider key to the box's
model calls on the way out. Both come from the same image and start with the rest of the install.

Setup's step 6, the **Isolation check**, runs from the setup screen, and **setup cannot finish until
it passes**. Press **Run the check**: the runner starts a test box on a network of its own and proves
that the box reaches neither the database, the internal listeners, this host nor another box. It
takes a minute or two. On a pass the screen says *The isolation check passed* and offers
**Finish and go to Home**. The same check stays available on **Maintenance** after setup, to run after
any change to the Docker host, its firewall or the box images; there it changes no setup step.

What the check needs, and what the install already does about each:

- **A host firewall that lets the runner reach the port it probes** (the UI port by default; see
  *A port this host listens on* below). The third row of the table under *Measured where the default
  works* is a stock Ubuntu install, and **no choice of port avoids it**: `ufw` defaults to
  `deny (incoming)`, so the runner's own connection to the host is dropped and the check cannot
  confirm its target.
  Measured on Ubuntu 26.04 with Docker 29.10.1, `ufw` active with only its defaults: a container on
  the install's `edge` network reached **no** host address on the UI port -- `172.28.1.1`,
  `172.17.0.1` and the host's LAN addresses all timed out -- while ICMP to the gateway succeeded, so
  it is the firewall and not routing. Allow the runner's network to that port:

  ```bash
  sudo ufw allow from 172.28.1.0/24 to any port 8080 proto tcp comment 'OAF runner isolation check'
  ```

  Use your own `OAF_EDGE_SUBNET` and `OAF_UI_PORT` if you changed either.

  **This does not weaken what the check proves, and the reason is worth knowing.** A run's box is on
  a per-run network the runner creates `Internal` **and** in isolated gateway mode, and the runner
  reads that back from the daemon before trusting it, because a daemon older than 28 accepts the
  isolated-gateway option and ignores it. A box's isolation is enforced by the container engine and
  never depended on the host firewall -- so the rule above opens a port to the platform's own runner
  and changes nothing a box can do. Measured on a network built exactly that way: a box reached
  neither the host's UI port, nor the runner's listener, nor the database's address, with a positive
  control confirming the probe could connect where it was allowed.

- **The container engine.** The runner reaches it through the socket's group, which it reads from
  the socket and joins each time it starts ([Install, Settings](install.md#settings)). Nothing needs
  setting.
- **Its test box image.** The check starts a small image (`busybox`, pinned by digest in
  `release.yaml` as `runner-check`), and Docker does not pull an image when a container is created.
  The install pulls it for you with the one-shot `pull-runner-check` and gives the runner the same
  reference (`OAF_RUNNER_CHECK_IMAGE`), so the check never answers that the image is missing on an
  install that started cleanly.
- **A port this host listens on.** To prove the box cannot reach the host, the check connects to a
  host port from inside the test box. A port with nothing listening refuses, which a probe cannot
  tell from no route, so the runner connects to that port itself first and the check **does not
  pass** when it cannot: an unverifiable target is not a clean result. The install therefore
  defaults the port to **the UI port**, which it publishes itself, so nothing needs setting
  (the install passes it to the runner; unset or empty means the UI port, `8080` unless you set
  `OAF_UI_PORT`).

  It used to default to `22`, an SSH server. On a host that runs none, nothing listened there, the
  check could not pass, and setup could not finish (glue#724).

  **Measured where the default works, so you can tell whether yours is the exception.** Two
  connections are made to the same target, and they must come out opposite ways. The target is this
  host at the runner's own default gateway -- the gateway of the install's `edge` network,
  `172.28.1.1` unless you changed `OAF_EDGE_SUBNET` -- on the port named here. First **the runner**,
  from the `edge` network, connects to it, and it must be accepted; then **the test box**, from its
  isolated per-run network, connects to the same address and port, and it must not be. The box's
  half is enforced by the container engine and comes out the same on every host below. The runner's
  half is the one that varies, and what decides it is the address the port is published on and the
  host firewall, not the operating system:

  | host | `OAF_BIND_ADDR` | host firewall | the runner, to the UI port at its gateway | the check |
  |---|---|---|---|---|
  | Linux, native Docker 29.10.1 | `0.0.0.0` (default) | none, or the runner allowed | accepted | can pass |
  | Docker Desktop 29.9.3, macOS | `0.0.0.0` (default) | none | accepted | can pass |
  | Linux, native Docker 29.10.1 | `0.0.0.0` (default) | **`ufw` default `deny (incoming)`** | **dropped (times out)** | **cannot pass** |
  | either | a loopback address, e.g. `127.0.0.1` | any | **refused** | **cannot pass** |

  A box reaching that port is never what this table measures: in every row the box's connection is
  blocked, and "cannot pass" means the runner could not confirm its target, so the check had nothing
  to prove the box against.

  So the default holds on Docker Desktop as well as native Docker -- but **not if you bind to
  loopback**. [Install](install.md) offers `OAF_BIND_ADDR=127.0.0.1` for a shared machine, or when a
  reverse proxy on the same host is the only way in. Take that option and every port this install
  publishes is on host loopback, which the runner cannot reach at its gateway, so there is no OAF
  port left to name below: give the check a port some *other* service on this host listens on, on
  an address the runner's network can route to.

  If that port is not reachable from the runner's network on your host, name one that is, as a JSON
  list, before `docker compose up`:

  ```bash
  export OAF_RUNNER_CHECK_HOST_PORTS='[443]'
  docker compose up -d
  ```

  The runner says which case it is in on its own log, and the two are different findings:

  ```text
  runner check target accepts nothing from the runner: box_reached_host
  ```

  means the port named here has no listener, so the check could not be run — not that a box reached
  this host. See oaf-runner#120.

When the check does not pass, the screen lists each problem in words, and **Run the check again**
re-runs it once you have fixed the host. The four steps below tell where the problem is. Run them from
the folder that holds `compose.yaml`, with the same settings as the install, in order: each one
assumes the one before it passed.

## 1. Both services are running

```bash
docker compose ps runner broker
```

Both show `running`. If either keeps restarting or has exited, it says why on its last log line:

```bash
docker compose logs --tail 20 runner broker
```

A runner or broker that will not start logs `oaf-runner refuses to start: <reason>` (or
`oaf-runner-broker refuses to start: <reason>`) and exits with code 78: a setting is wrong, not the
image. The usual reason is an address range: the runner refuses to start unless every network it is
attached to lies inside `172.28.0.0/16`, which happens when `OAF_INTERNAL_SUBNET` or `OAF_EDGE_SUBNET`
was set to a range outside it ([Install, Settings](install.md#settings)).

## 2. The API reaches the runner

The egress allowlist is served by the runner itself, so reading it through the API proves that the
API reaches the runner and the runner reaches the database. Sign in as the operator
([Add an AI provider key, Sign in to the API](provider-key.md#sign-in-to-the-api-from-a-terminal)), then:

```bash
oaf -o /dev/null -w '%{http_code}\n' "$API/v1/operator/egress-allowlist"
```

`200` passes. `502` or `503` means the API could not reach the runner: go back to step 1.

## 3. The runner can use the container engine

The runner needs the host's container engine to start boxes. It joins the socket's group when it
starts, and says so:

```bash
docker compose logs --no-log-prefix runner | grep -E 'runner start:|failed: ConnectError'
```

A line `runner start: uid 10001 with the group of /var/run/docker.sock (<group>)` (one per start
of the runner), and no `box event stream failed: ConnectError` after the last one, passes. `runner start: /var/run/docker.sock is not a
socket` means the engine socket is not where the install mounts it from: on this host the Docker
engine must listen on `/var/run/docker.sock`. If the runner logs `ConnectError` after a good start
line, something other than the socket's group refuses it: permissions other than the usual
`root:<group>` mode `660` (compare `ls -l /var/run/docker.sock`), an SELinux label on the socket,
or user-namespace remapping on the Docker daemon.

A runner that has been up for a long time may no longer have its start line, because only the newest
30 MB of its log is kept. When no run is in progress, `docker compose restart runner` prints it again.

`docker compose exec runner ...` is not a test of this: it runs as root, which the socket admits
whatever its group.

## 4. An agent answers

The full check is a real run: the runner starts a box, the box asks the model through the broker, and
the answer comes back. It needs a provider whose test passed and, if that provider needed an
allowlist entry, the entry's `provider` route kind as well as `key_test`
([Add an AI provider key, Add the allowlist entry](provider-key.md#add-the-allowlist-entry)).

In the UI, open **Agents**, then **New agent**. On **Try an agent**, choose the provider and a model,
press **Create and publish**, type a short question and press **Ask**. The run opens, and it passes
when it ends **Done** with the model's answer.

If the run fails, open its events to see which step failed. When the provider's key test passed but
the run's model call fails, check that its allowlist entry has the `provider` route kind as well.

## What the health report says about runners

`GET /v1/operator/health` is the operator's health report. Judge the runner by the isolation check
and the steps above: an empty `runners` field or a `null` count in that report means *not reported*,
never *no runners* or zero.

## The runner's maintenance jobs

The runner also stops a suspended or deleted workspace's boxes straight away and sweeps its own
stopped-box rows. Both run under its own maintenance login, `oaf_runner_maintenance`, whose password
file `bootstrap` writes like every other service's; the install gives it to the runner and to nothing
else.
