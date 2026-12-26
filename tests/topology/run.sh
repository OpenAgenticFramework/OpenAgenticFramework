#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# The separate-hosts topology gate (ruling T2, phase 2 Task 12; exit lines E9 and E2). One install
# from compose.yaml across four hosts -- the API with its database, the orchestrator, the trigger
# workers, the runner with its broker and boxes (tests/topology/hosts.yaml) -- each host with its
# own networks and its own disk, talking to the others only through its gateway over a WireGuard
# mesh. Then the smoke and the isolation checks across them. Prints one `PASS|FAIL <check>` line per
# check and `topology gate: PASS|FAIL`. Always tears down.
#
#   tests/topology/run.sh            the gate
#   tests/topology/run.sh --plain    the negative control: the mesh replaced by a plain bridge.
#                                    Must print `FAIL encryption`.
#
# Optional: OAF_TOPOLOGY_PLANT=database,internal_listener,other_box,egress,cleartext_udp   planted
#             faults, each taking away what one check is for (the first four: see
#             e2e/topology/test_topology.py; `cleartext_udp` sends one cleartext UDP datagram
#             between two hosts, to the WireGuard port); each named check must print FAIL.
#           OAF_TOPOLOGY_PROJECT   compose project (oaf-smoke-topo-*; default per pid).
#
# How the hosts are modelled on one Docker engine, and what that does and does not prove, is in
# tests/topology/README.md. Heavy: the runner host, the build host or the self-hosted runner. Needs Docker with
# the kernel's WireGuard module, Compose v2, python3, curl, `ip`, and ghcr.io read access.
set -u
set -o pipefail
cd "$(dirname "$0")/../.."

fail() { echo "FAIL: $*"; exit 1; }

PLAIN=0
case "${1:-}" in
  "") ;;
  --plain) PLAIN=1 ;;
  *) fail "usage: tests/topology/run.sh [--plain]" ;;
esac
PROJECT="${OAF_TOPOLOGY_PROJECT:-oaf-smoke-topo-$$}"
case "$PROJECT" in oaf-smoke-topo-*) ;; *) fail "project name must start with oaf-smoke-topo-" ;; esac
PLAYWRIGHT_IMAGE="mcr.microsoft.com/playwright/python:v1.55.0-noble@sha256:640d578aae63cfb632461d1b0aecb01414e4e020864ac3dd45a868dc0eff3078"
DEADLINE_S=300
MAX_ITER=150
UP_TIMEOUT_S=420
DOWN_TIMEOUT_S=180
BROWSER_TIMEOUT_S=1200
UP_ATTEMPTS=3

command -v curl >/dev/null || fail "curl not found"
command -v python3 >/dev/null || fail "python3 not found"
command -v ip >/dev/null || fail "ip not found"
# shellcheck source=scripts/lib/bound.sh
. scripts/lib/bound.sh
TO=$(resolve_bound) || fail "$(bound_missing_message)"
docker compose version >/dev/null 2>&1 || fail "docker compose v2 not found"
[ -f compose.yaml ] || fail "compose.yaml missing"
# The runner reads the engine socket's group from the socket at start (OpenAgenticFramework#518).
unset OAF_DOCKER_GID
export OAF_TOPOLOGY_PLANT="${OAF_TOPOLOGY_PLANT:-}"
for p in ${OAF_TOPOLOGY_PLANT//,/ }; do
  case "$p" in database|internal_listener|other_box|egress|cleartext_udp) ;; *) fail "OAF_TOPOLOGY_PLANT: unknown fault '$p'" ;; esac
done

WORK=$(mktemp -d "${TMPDIR:-/tmp}/oaf-topology.XXXXXX") || fail "mktemp"
chmod 700 "$WORK"
mkdir -p "$WORK/keys" "$WORK/xchg"
TOPOLOGY="$WORK/topology.json"
# The inbound-email listener (`triggers-smtp`, profile `inbound-email`) is a service hosts.yaml
# places, on the triggers host: started like every other, on a host port picked below. The HTTPS front
# door (`caddy`, profile `tls`) is placed on the api host, beside the only two services it dials,
# and gets its 80 and 443 on host ports picked free below: with no OAF_PUBLIC_DOMAIN it serves
# `localhost` with Caddy's internal CA, so it needs neither a public name nor port 80 reachable.
files=(--project-directory . -f "$TOPOLOGY" -f e2e/first_run/compose.stub.yaml -f tests/fixtures/diag-sink/compose.yaml --profile e2e --profile inbound-email --profile tls)
dc() { docker compose -p "$PROJECT" "${files[@]}" "$@"; }
PROBE_PID=""
results=()
record() { results+=("$1"); echo "$1"; }

logs_safe() {
  local s
  for s in $(dc config --services 2>/dev/null); do
    echo "--- $s"
    if [ "$s" = bootstrap ]; then
      dc logs --no-color bootstrap 2>&1 | grep -F 'oaf-migrate bootstrap:'
    else
      dc logs --no-color "$s" 2>&1 | python3 -I scripts/first_run_link.py --redact
    fi
  done
}

cleanup() {
  docker rm -f "${PROJECT}-browser" >/dev/null 2>&1 || true
  touch "$WORK/xchg/stop" 2>/dev/null || true
  [ -n "$PROBE_PID" ] && { kill "$PROBE_PID" 2>/dev/null; wait "$PROBE_PID" 2>/dev/null; } || true
  # The boxes and run networks this install's runner made (label: the install id, which is the
  # compose project), before the project: a box still attached would keep a network from going.
  ids=$(docker ps -aq --filter "label=org.openagenticframework.install=$PROJECT" 2>/dev/null)
  # shellcheck disable=SC2086
  [ -z "$ids" ] || docker rm -f $ids >/dev/null 2>&1 || echo "WARN: could not remove this run's boxes" >&2
  if [ -f "$TOPOLOGY" ]; then
    OAF_FIRSTRUN_STUB_ADDR="${OAF_FIRSTRUN_STUB_ADDR:-127.0.0.1}" OAF_FIRSTRUN_STUB_PORT="${OAF_FIRSTRUN_STUB_PORT:-1}" \
    OAF_DIAG_SINK_ADDR="${OAF_DIAG_SINK_ADDR:-127.0.0.1}" OAF_DIAG_SINK_PORT="${OAF_DIAG_SINK_PORT:-1}" \
      "$TO" "$DOWN_TIMEOUT_S" docker compose -p "$PROJECT" "${files[@]}" down -v --remove-orphans >/dev/null 2>&1 \
      || echo "WARN: teardown of project $PROJECT failed; remove it by hand" >&2
  fi
  for n in $(docker network ls -q --filter "label=org.openagenticframework.install=$PROJECT" 2>/dev/null); do
    docker network rm "$n" >/dev/null 2>&1 || echo "WARN: could not remove network $n" >&2
  done
  rm -rf "$WORK"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# --- the gateway image and the mesh keys ----------------------------------------------------
# Built here, tagged by its Dockerfile's hash, pushed nowhere; a second run reuses it.
MESH_IMAGE="oaf-smoke-topology-mesh:$(sha256sum tests/topology/mesh/Dockerfile | cut -c1-12)"
if ! docker image inspect "$MESH_IMAGE" >/dev/null 2>&1; then
  "$TO" 600 docker build -q -t "$MESH_IMAGE" tests/topology/mesh >/dev/null || fail "building $MESH_IMAGE"
fi
echo "topology: gateway image $MESH_IMAGE"
# One key pair per host, for this run only. A private key goes from `wg genkey` through a shell
# variable into a file in this run's 0700 directory, never into an argument or a log. The file is
# 0644 inside that directory because the gateway reads it as root with every capability dropped
# but the four it needs (none of them DAC_OVERRIDE), so as "other".
hosts=$(python3 -I -c '
import sys; sys.path.insert(0, "tests/topology"); import topology
print(" ".join(topology.load_hosts("tests/topology/hosts.yaml")["hosts"]))') || fail "reading hosts.yaml"
if [ "$PLAIN" = 0 ]; then
  for h in $hosts; do
    key=$(docker run --rm --network none "$MESH_IMAGE" wg genkey) || fail "generating $h's key"
    ( umask 022; printf '%s\n' "$key" > "$WORK/keys/$h.key" ) || fail "writing $h's key"
    printf '%s\n' "$key" | docker run --rm -i --network none "$MESH_IMAGE" wg pubkey > "$WORK/keys/$h.pub" \
      || fail "deriving $h's public key"
    key=""
  done
fi

# --- addresses ------------------------------------------------------------------------------
STUB_ADDR="${OAF_FIRSTRUN_STUB_ADDR:-$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -1)}"
[ -n "$STUB_ADDR" ] || fail "could not find the host's private address for the stubs; set OAF_FIRSTRUN_STUB_ADDR"
export OAF_FIRSTRUN_STUB_ADDR="$STUB_ADDR" OAF_DIAG_SINK_ADDR="$STUB_ADDR"
pick_ports() {
  read -r OAF_API_PORT OAF_UI_PORT OAF_FIRSTRUN_STUB_PORT OAF_DIAG_SINK_PORT OAF_SMTP_PORT OAF_HTTP_PORT OAF_HTTPS_PORT < <(python3 -I -c '
import socket, sys
a, b, c, d, e, f, g = (socket.socket() for _ in range(7))
a.bind((sys.argv[2], 0)); b.bind((sys.argv[2], 0))
for s in (c, d):
    s.bind((sys.argv[1], 0))
for s in (e, f, g):
    s.bind((sys.argv[2], 0))
print(*(s.getsockname()[1] for s in (a, b, c, d, e, f, g)))
' "$STUB_ADDR" "$OAF_BIND_ADDR") || fail "could not pick free ports"
  [ -n "${OAF_HTTPS_PORT:-}" ] || fail "could not pick free ports"
  export OAF_API_PORT OAF_UI_PORT OAF_FIRSTRUN_STUB_PORT OAF_DIAG_SINK_PORT OAF_SMTP_PORT OAF_HTTP_PORT OAF_HTTPS_PORT
}
# Publish where a clean install does, the wildcard address (glue#756, as scripts/first_run.sh): the
# isolation check (setup step 6) probes the host at the runner's gateway on the UI port, and a port
# published on host loopback is refused there, so setup stopped at step 6. api, ui and smtp are
# picked free on this address in pick_ports.
export OAF_BIND_ADDR=0.0.0.0
# shellcheck source=scripts/lib/subnets.sh
. scripts/lib/subnets.sh

render() {
  # The install as Docker resolves it, with every ${...} kept; then placed on the hosts.
  docker compose -f compose.yaml config --no-interpolate --format json > "$WORK/compose.json" \
    || fail "docker compose config"
  local plain=()
  [ "$PLAIN" = 1 ] && plain=(--plain)
  python3 -I tests/topology/topology.py render --hosts tests/topology/hosts.yaml \
    --compose-json "$WORK/compose.json" --internal-subnet "$OAF_INTERNAL_SUBNET" \
    --edge-subnet "$OAF_EDGE_SUBNET" --keys-dir "$WORK/keys" --mesh-image "$MESH_IMAGE" \
    ${plain[@]+"${plain[@]}"} > "$TOPOLOGY" || fail "rendering the topology"
  python3 -I tests/topology/topology.py check --hosts tests/topology/hosts.yaml --topology "$TOPOLOGY" \
    || { record "FAIL separate hosts (tests/topology/topology.py check)"; fail "the topology is not separate hosts"; }
}
pick_ports
pick_subnets || fail "could not pick free subnets inside 172.28.0.0/16"
render
record "PASS separate hosts: no network or volume shared between hosts; every dialled name on the dialler's host"
echo "topology: internal=$OAF_INTERNAL_SUBNET edge=$OAF_EDGE_SUBNET $([ "$PLAIN" = 1 ] && echo '(PLAIN: no tunnel)')"

"$TO" 900 docker pull -q "$PLAYWRIGHT_IMAGE" >/dev/null || fail "pulling $PLAYWRIGHT_IMAGE"

# --- up -------------------------------------------------------------------------------------
attempt=0
while :; do
  attempt=$((attempt + 1))
  # Two run workers on the orchestrator host: a worker drives one run at a time, and the sibling
  # check needs a held box alive while another run probes it.
  up_out=$("$TO" "$UP_TIMEOUT_S" docker compose -p "$PROJECT" "${files[@]}" up -d --scale orchestrator-worker=2 2>&1) && { echo "$up_out" | tail -3; break; }
  echo "$up_out" | tail -20
  if [ "$attempt" -lt "$UP_ATTEMPTS" ] \
     && echo "$up_out" | grep -qiE 'port is already allocated|address already in use|pool overlaps|overlaps with other'; then
    echo "port or subnet clash on attempt $attempt; retrying with new ones"
    "$TO" "$DOWN_TIMEOUT_S" docker compose -p "$PROJECT" "${files[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
    pick_ports
    pick_subnets || fail "could not pick free subnets inside 172.28.0.0/16"
    render
    continue
  fi
  logs_safe | tail -150
  fail "docker compose up (attempt $attempt)"
done
API_URL="http://localhost:${OAF_API_PORT}"
UI_URL="http://localhost:${OAF_UI_PORT}"
STUB_URL="http://${STUB_ADDR}:${OAF_FIRSTRUN_STUB_PORT}"
SINK_URL="http://${STUB_ADDR}:${OAF_DIAG_SINK_PORT}"
MAIL_ADDR=$(dc port mail-catcher 8025 2>/dev/null | head -n 1) || MAIL_ADDR=""
MAIL_SMTP=$(dc port mail-catcher 1025 2>/dev/null | head -n 1) || MAIL_SMTP=""
[ -n "$MAIL_ADDR" ] && [ -n "$MAIL_SMTP" ] || fail "the mail catcher published no port"

start=$SECONDS i=0 ready=""
while [ "$i" -lt "$MAX_ITER" ] && [ $((SECONDS - start)) -lt "$DEADLINE_S" ]; do
  i=$((i + 1))
  h=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://127.0.0.1:${OAF_API_PORT}/readyz" 2>/dev/null)
  c=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://127.0.0.1:${OAF_UI_PORT}/config.json" 2>/dev/null)
  s=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "${STUB_URL}/api/tags" 2>/dev/null)
  m=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "${SINK_URL}/sink/requests" 2>/dev/null)
  if [ "$h" = 200 ] && [ "$c" = 200 ] && [ "$s" = 200 ] && [ "$m" = 200 ]; then ready=yes; break; fi
  sleep 2
done
if [ -z "$ready" ]; then
  dc ps -a 2>&1; logs_safe | tail -200
  fail "stack not ready after ${i} polls: readyz=$h config.json=$c stub=$s sink=$m"
fi
echo "topology: api ready on the api host after ${i} polls"

# --- the smoke across hosts -----------------------------------------------------------------
# Every long-running service on every host is running, and every setting that crosses a host
# (x-topology.dials in the rendered file) gets an answer from the service on the far side: an HTTP
# status from a URL, a Postgres reply to an SSLRequest from a database address. An answer, not a
# connect: an import accepts a connection before its far side does, so a connect proves nothing.
SPEAKS='
import os, socket, sys, urllib.error, urllib.request
bad = []
for item in sys.argv[1:]:
    kind, _, ref = item.partition("=")
    try:
        if kind == "http":
            url = os.environ[ref].rstrip("/") + "/healthz"
            try:
                with urllib.request.urlopen(url, timeout=5) as r:
                    code = r.status
            except urllib.error.HTTPError as exc:
                code = exc.code
            print(f"{ref}: HTTP {code}")
        else:
            host, port = os.environ[ref + "_HOST"], int(os.environ[ref + "_PORT"])
            s = socket.create_connection((host, port), timeout=5)
            s.settimeout(5)
            s.sendall((8).to_bytes(4, "big") + (80877103).to_bytes(4, "big"))
            got = s.recv(1)
            s.close()
            if got not in (b"S", b"N"):
                raise OSError(f"no Postgres reply ({got!r})")
            print(f"{ref}_HOST: Postgres answered")
    except (OSError, KeyError, ValueError) as exc:
        bad.append(f"{item}: {type(exc).__name__}: {exc}")
print("\n".join(bad) if bad else "all answered")
sys.exit(1 if bad else 0)
'
smoke_ok=1
asked=0
while IFS=$'\t' read -r svc checks; do
  [ -n "$svc" ] || continue
  asked=$((asked + 1))
  out=""
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    # shellcheck disable=SC2086
    # </dev/null: `exec` reads stdin, and here stdin is the list this loop is reading.
    out=$("$TO" 60 docker compose -p "$PROJECT" "${files[@]}" exec -T "$svc" python -c "$SPEAKS" $checks 2>&1 </dev/null) && break
    sleep 3
  done
  if [ "$(printf '%s\n' "$out" | tail -1)" = "all answered" ]; then
    echo "topology: smoke: $svc reaches across hosts: $(printf '%s' "$out" | grep -v '^all answered' | paste -sd ';' -)"
  else
    smoke_ok=0
    echo "topology: smoke: $svc does NOT reach across hosts: $out"
  fi
done < <(python3 -I -c '
import json, sys
for svc, checks in json.load(open(sys.argv[1]))["x-topology"]["dials"].items():
    print(svc + "\t" + " ".join(checks))' "$TOPOLOGY")
# Reconciled against the rendered file: a loop that stopped early would otherwise pass on the
# diallers it never asked.
want_dials=$(python3 -I -c 'import json, sys; print(len(json.load(open(sys.argv[1]))["x-topology"]["dials"]))' "$TOPOLOGY")
[ "$asked" = "$want_dials" ] || { smoke_ok=0; echo "topology: smoke: asked $asked dialler(s) of $want_dials"; }
echo "topology: smoke: asked $asked of $want_dials dialler(s)"
not_running=$(python3 -I -c '
import json, subprocess, sys
doc = json.load(open(sys.argv[1]))
# Every service but the one-shots; a gateway is restart "no" and long-running.
want = [n for n, s in doc["services"].items()
        if str(s.get("restart", "")) != "no"
        or (s.get("labels") or {}).get("org.openagenticframework.topology.role") == "gateway"]
ps = subprocess.run(sys.argv[2:] + ["ps", "--format", "json"], capture_output=True, text=True).stdout.strip()
rows = json.loads(ps) if ps.startswith("[") else [json.loads(l) for l in ps.splitlines() if l.strip()]
state = {c["Service"]: c["State"] for c in rows}
if not state:
    sys.exit("docker compose ps listed nothing")
print(" ".join(n + "=" + (state.get(n) or "absent") for n in want if state.get(n) != "running"))
' "$TOPOLOGY" docker compose -p "$PROJECT" "${files[@]}" 2>&1) || not_running="(could not list: $not_running)"
[ -z "$not_running" ] || { smoke_ok=0; echo "topology: smoke: not running: $not_running"; }
who=$(dc exec -T api python -c '
import psycopg
from oaf_api.settings import Settings
with psycopg.connect(Settings().database_conninfo(), connect_timeout=5) as c:
    print(c.execute("SELECT current_user").fetchone()[0])
' 2>&1) || who="error: $who"
[ "$who" = oaf_app ] || { smoke_ok=0; echo "topology: smoke: api connects as '$who', not oaf_app"; }
if [ "$smoke_ok" = 1 ]; then
  record "PASS smoke: every service running on its host, every setting that crosses a host answered"
else
  record "FAIL smoke: a service is down or a setting that crosses a host got no answer"
fi

# --- the setup link, the helper, the browser ------------------------------------------------
start=$SECONDS i=0 state=""
while [ "$i" -lt "$MAX_ITER" ] && [ $((SECONDS - start)) -lt "$DEADLINE_S" ]; do
  i=$((i + 1))
  state=$(dc ps -a --format '{{.State}} {{.ExitCode}}' first-boot 2>/dev/null | head -1)
  case "$state" in exited*) break ;; esac
  sleep 2
done
[ "$state" = "exited 0" ] || { logs_safe | tail -100; fail "first-boot did not exit 0 (state: '${state:-none}')"; }
dc logs --no-color --no-log-prefix first-boot 2>/dev/null | python3 -I scripts/first_run_link.py >/dev/null \
  || fail "the setup link in first-boot's log"

python3 -I tests/topology/probe.py --xchg "$WORK/xchg" --project "$PROJECT" --topology "$TOPOLOGY" \
  --deadline-s "$BROWSER_TIMEOUT_S" &
PROBE_PID=$!

SECRETS_ENV="$WORK/browser.env"
( umask 077; printf 'OAF_DIAG_SINK_KEY=%s\n' "${OAF_DIAG_SINK_KEY:-sk-PLANTED-diag}" > "$SECRETS_ENV" ) \
  || fail "writing the browser's env file"
# As in scripts/first_run.sh: the browser must not see Docker's own network changes (#137).
BROWSER_SECURITY=(--cap-drop ALL --security-opt no-new-privileges
                  --security-opt "seccomp=$PWD/e2e/first_run/no-network-events.seccomp.json")
echo "topology: running the browser test"
dc logs --no-color --no-log-prefix first-boot 2>/dev/null \
  | python3 -I scripts/first_run_link.py \
  | "$TO" "$BROWSER_TIMEOUT_S" docker run --rm -i --name "${PROJECT}-browser" \
      --network host "${BROWSER_SECURITY[@]}" --user "$(id -u):$(id -g)" -e HOME=/tmp \
      -e OAF_FIRSTRUN_UI_URL="$UI_URL" -e OAF_FIRSTRUN_API_URL="$API_URL" -e OAF_FIRSTRUN_STUB_URL="$STUB_URL" \
      -e OAF_DIAG_SINK_URL="$SINK_URL" -e OAF_FIRSTRUN_MAIL_URL="http://${MAIL_ADDR}" -e OAF_FIRSTRUN_MAIL_SMTP="$MAIL_SMTP" \
      --env-file "$SECRETS_ENV" -e OAF_TOPOLOGY_PLANT="$OAF_TOPOLOGY_PLANT" -e OAF_TOPOLOGY_XCHG=/xchg \
      -v "$PWD/e2e/first_run:/e2e:ro" -v "$PWD/e2e/diagnostic:/e2e-diag:ro" -v "$PWD/e2e/topology:/e2e-topo:ro" \
      -v "$WORK/xchg:/xchg" -w /tmp \
      "$PLAYWRIGHT_IMAGE" sh -c 'set -e
        python3 -m pip install -q --no-cache-dir --disable-pip-version-check --require-hashes \
          --only-binary :all: --target /tmp/pkgs -r /e2e/requirements.txt </dev/null >&2
        exec python3 -I /e2e-topo/run.py' 2>&1 | tee "$WORK/browser.log"
rc=$?
grep -E '^TOPOLOGY-LINE (PASS|FAIL) ' "$WORK/browser.log" | sed 's/^TOPOLOGY-LINE //' > "$WORK/lines"
while IFS= read -r l; do results+=("$l"); done < "$WORK/lines"
if [ ! -s "$WORK/lines" ] || [ "$rc" -ne 0 ] && ! grep -q '^FAIL ' "$WORK/lines"; then
  # The test stopped before (or without) reporting a check: that is a failure of its own.
  record "FAIL the browser test (exit $rc) stopped without reporting its checks; see its output above"
  dc ps -a 2>&1 | tail -60
  logs_safe | tail -150
fi

# --- encryption between hosts ---------------------------------------------------------------
# What each host sent and received on the underlay, captured by its gateway from the start. Every
# IP packet between two hosts counts, whatever its protocol, and is WireGuard only when it is a UDP
# datagram whose payload opens with a WireGuard message header -- type 1 to 4, then three reserved
# zero bytes -- not merely one on port 51820. Anything else between hosts is cleartext: TCP, UDP,
# ICMP or any other protocol. The one exception is an ICMP "unreachable" that quotes a WireGuard
# datagram (a peer whose tunnel was not up yet): it quotes headers only, never a payload, and it is
# counted and printed apart. The line also requires WireGuard traffic at every host, so it cannot
# pass on an idle mesh. With --plain the capture holds the cleartext TCP of every call between
# hosts; with the `cleartext_udp` plant, one cleartext UDP datagram sent to a peer's WireGuard port.
UNDERLAY=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["x-topology"]["underlay"])' "$TOPOLOGY") \
  || fail "reading the underlay subnet"
WG_FILTER='udp port 51820 and udp[8] >= 1 and udp[8] <= 4 and udp[9] = 0 and udp[10] = 0 and udp[11] = 0'
ICMP_WG_FILTER='icmp and icmp[0] = 3 and icmp[17] = 17 and icmp[30:2] = 51820'
BETWEEN="ip and src net $UNDERLAY and dst net $UNDERLAY"
case ",$OAF_TOPOLOGY_PLANT," in *,cleartext_udp,*)
  set -- $hosts
  far=$(python3 -I -c 'import json, sys; print(json.load(open(sys.argv[1]))["x-topology"]["hosts"][sys.argv[2]]["underlay"])' "$TOPOLOGY" "$2")
  # To the WireGuard port itself, so only the header check can tell it apart.
  dc exec -T "mesh-$1" sh -c "printf 'cleartext-plant' | socat -u - UDP:$far:51820" </dev/null \
    && echo "topology: PLANTED cleartext_udp: one cleartext UDP datagram from host $1 to host $2 ($far:51820)" \
    || echo "topology: could not plant cleartext_udp"
  sleep 2 ;;
esac
count() {  # $1 host, $2 filter: packets in that host's capture
  dc exec -T "mesh-$1" tcpdump -nr /tmp/underlay.pcap "$2" 2>/dev/null </dev/null | wc -l | tr -d ' \r'
}
enc_ok=1
enc_why=""
for h in $hosts; do
  clear=$(count "$h" "$BETWEEN and not ($WG_FILTER) and not ($ICMP_WG_FILTER)") || clear=""
  wg=$(count "$h" "$BETWEEN and $WG_FILTER") || wg=""
  unreach=$(count "$h" "$BETWEEN and $ICMP_WG_FILTER") || unreach=""
  tcp=$(count "$h" "$BETWEEN and tcp") || tcp=""
  echo "topology: encryption: host $h: ${clear:-?} cleartext packet(s) between hosts (${tcp:-?} TCP), ${wg:-?} WireGuard, ${unreach:-?} ICMP unreachable quoting WireGuard"
  case "$clear$wg$unreach$tcp" in *[!0-9]*|"") enc_ok=0; enc_why="$enc_why; host $h: could not read its capture"; continue ;; esac
  [ "$clear" -eq 0 ] || { enc_ok=0; enc_why="$enc_why; host $h: $clear cleartext packets between hosts ($tcp TCP)"; }
  [ "$wg" -gt 0 ] || { enc_ok=0; enc_why="$enc_why; host $h: no WireGuard traffic"; }
done
if [ "$enc_ok" = 1 ]; then
  record "PASS encryption: every packet between hosts was WireGuard"
else
  record "FAIL encryption${enc_why:+ (${enc_why#; })}"
fi

echo "--- topology gate$([ "$PLAIN" = 1 ] && echo ' (PLAIN)')${OAF_TOPOLOGY_PLANT:+ (planted: $OAF_TOPOLOGY_PLANT)}"
printf '%s\n' "${results[@]}"
for r in "${results[@]}"; do
  case "$r" in PASS*) ;; *) echo "topology gate: FAIL"; exit 1 ;; esac
done
echo "topology gate: PASS"
