#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# Bring the stack up from compose.yaml (generated from release.yaml) and check it: the pins, the
# health and config endpoints, the API's own database login, and a second up on the same volumes.
# Always tears down.
# Optional: OAF_SMOKE_EXTRA_COMPOSE=<file> adds an override file (used for negative controls).
#           OAF_SMOKE_FREE_PORTS=1 picks free host ports on 127.0.0.1 (shared hosts).
#           OAF_SMOKE_REPO_SLICE=0 skips slice 2's last line (NOT RUN, saying so). By default,
#           when the release has the pieces, the smoke ends with `smoke: agent opened a pull
#           request`: after this stack is torn down, the repo slice E2E on a fresh install
#           (scripts/first_run.sh, OAF_FIRSTRUN_SUITE=repo_slice). It needs openssl and port 443
#           on the host's private address, so only one may run per host at a time.
set -u
cd "$(dirname "$0")/.."

fail() { echo "FAIL: $*"; exit 1; }

PROJECT="${OAF_SMOKE_PROJECT:-oaf-smoke-$$}"
case "$PROJECT" in oaf-smoke-*) ;; *) fail "project name must start with oaf-smoke-" ;; esac
DEADLINE_S=180
MAX_ITER=90
UP_TIMEOUT_S=240
DOWN_TIMEOUT_S=120
UP_ATTEMPTS=3

command -v curl >/dev/null || fail "curl not found"
command -v python3 >/dev/null || fail "python3 not found"
# The bound comes from one place for every gate (#185); macOS has it as `gtimeout`. This used to
# name `timeout` at seven call sites and guard none of them, so on a Mac the script got as far as
# the first bounded command and died with `timeout: command not found` **after** starting to bring
# a stack up -- a failure in the middle rather than a refusal at the start.
# shellcheck source=scripts/lib/bound.sh
. "$(dirname "$0")/lib/bound.sh"
TO=$(resolve_bound) || fail "$(bound_missing_message)"
echo "bounded by: $TO"
docker compose version >/dev/null 2>&1 || fail "docker compose v2 not found"

# A plain install, as the README documents it (OpenAgenticFramework#518): nothing here tells the
# runner the engine socket's group. It reads that from the mounted socket at start
# (gen_compose.py RUNNER_START). This used to export OAF_DOCKER_GID from the host's socket, which is
# exactly what hid a plain `docker compose up` that could never start a box; the variable is unset
# so a caller's leftover value cannot hide it again.
unset OAF_DOCKER_GID
files=(-f compose.yaml)
[ -n "${OAF_SMOKE_EXTRA_COMPOSE:-}" ] && files+=(-f "$OAF_SMOKE_EXTRA_COMPOSE")
dc() { docker compose -p "$PROJECT" "${files[@]}" "$@"; }
# Logs safe to print in CI: bootstrap prints the oaf_maint password once, so its own output is
# reduced to its status lines (all prefixed "oaf-migrate bootstrap:"); other services print whole.
logs_safe() {
  local svcs
  if [ "$#" -gt 0 ]; then
    svcs=("$@")
  else
    # `mapfile` is bash 4 and macOS ships bash 3.2, so this read the services into nothing there
    # -- a second reason this script could not run on two of the three boxes, found by the sweep
    # #185 asked for rather than by the ticket's own symptom.
    svcs=()
    while IFS= read -r line; do [ -n "$line" ] && svcs+=("$line"); done < <(dc config --services 2>/dev/null)
  fi
  for s in "${svcs[@]}"; do
    if [ "$s" = bootstrap ]; then
      dc logs --no-color bootstrap 2>&1 | grep -F 'oaf-migrate bootstrap:'
    else
      dc logs --no-color "$s" 2>&1
    fi
  done
}

cleanup() {
  # The box the box-start line below makes and removes itself; here too in case that line died.
  docker rm -f "${PROJECT}-box" >/dev/null 2>&1 || true
  "$TO" "$DOWN_TIMEOUT_S" docker compose -p "$PROJECT" "${files[@]}" down -v --remove-orphans >/dev/null 2>&1 \
    || echo "WARN: teardown of project $PROJECT failed; remove it by hand" >&2
}
trap cleanup EXIT
trap 'exit 130' INT TERM

[ -f compose.yaml ] || fail "compose.yaml missing"

# Default path: with no environment, compose must render the documented defaults.
default_json=$(env -i PATH="$PATH" HOME="${HOME:-/tmp}" docker compose -f compose.yaml config --format json 2>&1) \
  || fail "compose config (defaults): $default_json"
printf '%s' "$default_json" | python3 -I -c '
import json, sys
c = json.load(sys.stdin)["services"]
api, ui = c["api"], c["ui"]
got = {
    "api host port": str(api["ports"][0]["published"]),
    "ui host port": str(ui["ports"][0]["published"]),
    "OAF_API_BASE_URL": ui["environment"]["OAF_API_BASE_URL"],
    "OAF_ALLOWED_ORIGINS": api["environment"]["OAF_ALLOWED_ORIGINS"],
}
want = {
    "api host port": "8000",
    "ui host port": "8080",
    "OAF_API_BASE_URL": "http://localhost:8000",
    "OAF_ALLOWED_ORIGINS": "[\"http://localhost:8080\"]",
}
bad = {k: (got[k], want[k]) for k in want if got[k] != want[k]}
if bad:
    print("defaults differ (got, want):", bad); sys.exit(1)
' || fail "compose.yaml defaults are not the documented ones"

# release.yaml is the source of image pins; compose.yaml is generated from it and must agree.
# Read from compose.yaml alone: an override file (a test device) may swap images for local builds.
# With every profile the file declares enabled: `config --images` leaves out a service under a
# profile that is not enabled, and Engine A's image is named only by `pull-engines-engine-a`, which
# is under the `engine-a` profile (opt-in, the image is private). The `up` below still runs without
# it, which is the install a person without registry access gets.
want=$(python3 -I scripts/gen_compose.py --images release.yaml 2>&1) || fail "release.yaml: $want"
all_profiles=()
for prof in $(sed -n 's/^    profiles: \[\(.*\)\]$/\1/p' compose.yaml | tr ',' '\n' | tr -d ' ' | sort -u); do
  all_profiles+=(--profile "$prof")
done
have=$(docker compose -f compose.yaml "${all_profiles[@]}" config --images 2>&1) || fail "compose config: $have"
for img in $want; do
  echo "$have" | grep -qxF "$img" || fail "compose.yaml does not run $img from release.yaml"
done
grep -nE 'oaf:oaf|:-oaf\}' compose.yaml && fail "compose.yaml carries a built-in database password"

# The three topology rules -- who publishes a port, who gets the engine socket, who sees which
# password file -- read from resolved `docker compose config` output rather than from the file's
# text, together with nine controls (OpenAgenticFramework#158). Resolution is what makes them
# hold: an equivalent spelling of a mount or a port is one spelling by the time this sees it, and a
# volume ALIAS -- which compose leaves in place -- is resolved by the checker itself from the
# resolved top-level volumes map. Cheap, pulls nothing, and before the `up`, so a topology fault is
# reported as itself rather than as whatever the stack then does.
scripts/check_topology.sh || fail "the compose topology gate"

pick_ports() {
  # One process holds both sockets until it has printed both, so the two ports differ.
  read -r OAF_API_PORT OAF_UI_PORT < <(python3 -I -c '
import socket
a, b = socket.socket(), socket.socket()
a.bind(("127.0.0.1", 0)); b.bind(("127.0.0.1", 0))
print(a.getsockname()[1], b.getsockname()[1])
') || fail "could not pick free ports"
  [ -n "${OAF_API_PORT:-}" ] && [ -n "${OAF_UI_PORT:-}" ] || fail "could not pick free ports"
  export OAF_API_PORT OAF_UI_PORT
}

if [ "${OAF_SMOKE_FREE_PORTS:-0}" = 1 ]; then
  export OAF_BIND_ADDR=127.0.0.1
  pick_ports
  # And free subnets, for the same reason: another project on this host may hold the defaults.
  # shellcheck source=scripts/lib/subnets.sh
  . "$(dirname "$0")/lib/subnets.sh"
  pick_subnets || fail "could not pick free subnets inside 172.28.0.0/16"
  echo "smoke: subnets internal=$OAF_INTERNAL_SUBNET edge=$OAF_EDGE_SUBNET runner=$OAF_RUNNER_ADDRESS"
fi
API_PORT="${OAF_API_PORT:-8000}"
UI_PORT="${OAF_UI_PORT:-8080}"

# `-d` deliberately, and this is the call site that keeps it (#262). The question here is "can the
# stack be created at all on this host" -- the answer that decides whether to repick ports and
# subnets and retry. `--wait` would fold a second question into that one: a service that starts and
# never becomes healthy would arrive at the clash grep below, not match it, and be reported as the
# attempt failing, with the health evidence a retry has already torn down. What `-d` here does NOT
# answer is whether `up` returns 0 for the right reason -- it returns 0 once the containers are
# created, so a one-shot nobody waits for passes it. The second up below carries that question.
attempt=0
while :; do
  attempt=$((attempt + 1))
  up_out=$("$TO" "$UP_TIMEOUT_S" docker compose -p "$PROJECT" "${files[@]}" up -d 2>&1) && { echo "$up_out" | tail -5; break; }
  echo "$up_out" | tail -20
  # A clash on a port or a subnet is another project on this host taking what was picked between
  # the pick and this `up` (subnets.sh reserves nothing), so both are picked again and retried.
  if [ "${OAF_SMOKE_FREE_PORTS:-0}" = 1 ] && [ "$attempt" -lt "$UP_ATTEMPTS" ] \
     && echo "$up_out" | grep -qiE 'port is already allocated|address already in use|pool overlaps|overlaps with other'; then
    echo "port or subnet clash on attempt $attempt; retrying with new ones"
    "$TO" "$DOWN_TIMEOUT_S" docker compose -p "$PROJECT" "${files[@]}" down -v --remove-orphans >/dev/null 2>&1 \
      || echo "WARN: teardown between attempts failed" >&2
    pick_ports
    pick_subnets || fail "could not pick free subnets inside 172.28.0.0/16"
    API_PORT="$OAF_API_PORT"; UI_PORT="$OAF_UI_PORT"
    continue
  fi
  logs_safe | tail -100
  fail "docker compose up (attempt $attempt)"
done

check_config_json() {
  # config.json must parse as JSON and carry the API address as a value.
  printf '%s' "$1" | python3 -I -c '
import json, sys
want = sys.argv[1]
def values(x):
    if isinstance(x, dict):
        for v in x.values(): yield from values(v)
    elif isinstance(x, list):
        for v in x: yield from values(v)
    else:
        yield x
sys.exit(0 if want in list(values(json.load(sys.stdin))) else 1)
' "http://localhost:${API_PORT}" 2>/dev/null
}

wait_ready() {
  # $1: label. Polls until healthz, readyz and config.json are all good, bounded twice.
  local start=$SECONDS i=0 healthz=bad readyz=bad config=bad
  while [ "$i" -lt "$MAX_ITER" ] && [ $((SECONDS - start)) -lt "$DEADLINE_S" ]; do
    i=$((i + 1))
    body=$(curl -fsS --max-time 3 "http://127.0.0.1:${API_PORT}/healthz" 2>/dev/null) && echo "$body" | grep -qw ok && healthz=ok || healthz=bad
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://127.0.0.1:${API_PORT}/readyz" 2>/dev/null)
    [ "$code" = 200 ] && readyz=ok || readyz=bad
    cfg=$(curl -fsS --max-time 3 "http://127.0.0.1:${UI_PORT}/config.json" 2>/dev/null) && check_config_json "$cfg" && config=ok || config=bad
    if [ "$healthz" = ok ] && [ "$readyz" = ok ] && [ "$config" = ok ]; then
      echo "smoke: ok $1 (healthz, readyz, config.json after ${i} polls)"
      return 0
    fi
    sleep 2
  done
  echo "--- docker compose ps"; dc ps -a 2>&1
  echo "--- docker compose logs"; logs_safe | tail -200
  fail "$1: timeout after ${i} polls: healthz=$healthz readyz=$readyz config.json=$config"
}

internal_ready() {
  # $1: label. The api's internal listener, when release.yaml runs it (entry point `internal`,
  # service `api-internal`). It publishes no port, so it is asked from inside its own container.
  # Without this a listener that restart-loops would pass the smoke: `restart: unless-stopped`
  # keeps `up -d` at 0 and nothing above waits on it.
  local svcs
  svcs=$(dc config --services 2>&1) || fail "listing services: $svcs"
  if ! printf '%s\n' "$svcs" | grep -qx api-internal; then
    echo "smoke: NOT RUN api-internal $1 (release.yaml runs no internal listener)"
    return 0
  fi
  local start=$SECONDS i=0 out=""
  while [ "$i" -lt "$MAX_ITER" ] && [ $((SECONDS - start)) -lt "$DEADLINE_S" ]; do
    i=$((i + 1))
    if out=$(dc exec -T api-internal python -c '
import sys, urllib.request
# urlopen raises on any 4xx or 5xx; the status is checked as well, without `assert`, which
# PYTHONOPTIMIZE would remove.
for p in ("/healthz", "/readyz"):
    with urllib.request.urlopen("http://127.0.0.1:9000" + p, timeout=3) as r:
        if r.status != 200:
            sys.exit(f"{p} answered {r.status}")
print("ready")
' 2>&1) && [ "$out" = ready ]; then
      echo "smoke: ok api-internal $1 (healthz, readyz on 9000 after ${i} polls)"
      return 0
    fi
    sleep 2
  done
  echo "--- docker compose ps"; dc ps -a 2>&1
  echo "--- api-internal logs"; logs_safe api-internal | tail -100
  fail "api-internal $1: not ready after ${i} polls: $out"
}

wait_ready "first up"
internal_ready "first up"

# The API logs in as its own role, from its own password file, and sees no other login's file.
who=$(dc exec -T api python -c '
import psycopg
from oaf_api.settings import Settings
with psycopg.connect(Settings().database_conninfo(), connect_timeout=5) as c:
    print(c.execute("SELECT current_user").fetchone()[0])
' 2>&1) || fail "api login check: $who"
[ "$who" = oaf_app ] || fail "api connects as '$who', not oaf_app"
echo "smoke: ok api connects as oaf_app"

# M3's vault is CONFIGURED in the running container, and its volume really takes a file
# (OpenAgenticFramework#173). Asserted here rather
# than against the compose file, because the file was never the question: `build_master_keys`
# returns `VaultNotConfigured` -- and every operator vault route then answers `vault.unavailable` --
# "when either setting is missing", which is its own docstring. So the two conditions it branches on
# are what this checks, in the deployed container, plus the half no file assertion can see: whether
# `secrets-init`'s chown actually left the volume writable by this process, which is what lets a key
# be created at all.
#
# It stops one step short of calling the route, and says so rather than implying otherwise: what is
# measured is the two settings resolving and a file actually being created in the volume, not a 200
# from an operator vault route.
#
# The second half is the control for the first: the same reading, with the setting removed, must
# report the pre-fix state. Without it a check that passed unconditionally would read identically.
# The pinned api may predate M3's settings (release.yaml pins oaf-api cded244, and oaf-api publishes
# an image only on a v* tag). Then there is no vault to check, and the probe would fail on a missing
# attribute rather than on the volume. Asked as a yes/no that must answer one of the two: a failed
# exec is a failure, never a skip, so this cannot quietly hide the check once the pin moves.
has_m3=$(dc exec -T api python -c '
from oaf_api.settings import Settings
print("yes" if "master_key_dir" in Settings.model_fields else "no")
' 2>&1) || fail "asking the api whether it has M3's settings: $has_m3"
case "$has_m3" in
  yes|no) ;;
  *) fail "asking the api whether it has M3's settings answered neither yes nor no: $has_m3" ;;
esac
if [ "$has_m3" = yes ]; then
vault=$(dc exec -T api python -c '
import os, sys
from oaf_api.settings import Settings


def prerequisites():
    """What build_master_keys branches on, plus a real write. Returns the reasons it would not
    build a vault, empty when it would.

    Plain returns rather than `assert`: an assert is removed under `python -O` or
    PYTHONOPTIMIZE=1, and then the vault_service_conninfo() call is not even evaluated -- the
    probe would print success having checked nothing. Found by a review round.
    """
    s = Settings()
    why = []
    if s.master_key_dir is None:
        why.append("OAF_MASTER_KEY_DIR is unset")
        return why
    if s.vault_service_conninfo() is None:
        why.append("the vault service login did not resolve")
    d = s.master_key_dir
    if not os.path.isdir(d):
        why.append(f"{d} is not a directory")
        return why
    # A real create, not os.access: that reads permission bits, and a volume can be mode 0700 and
    # mounted rw while a create still fails -- an exhausted quota, ENOSPC, a read-only filesystem
    # underneath. LocalFileMasterKey creates each key with O_EXCL at 0600, so this does the same
    # with a name that is not a key.
    probe = os.path.join(d, ".smoke-write-probe")
    try:
        fd = os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, b"probe")
            os.fsync(fd)
        finally:
            os.close(fd)
            os.unlink(probe)
    except OSError as exc:
        why.append(f"could not create a file in {d}: {exc}")
    return why


first = prerequisites()
print("configured" if not first else "not-configured " + "; ".join(first))

# The control: the SAME function, with the setting removed, must report a reason. Printing a
# setting value proved nothing about this check -- it never re-ran it.
os.environ.pop("OAF_MASTER_KEY_DIR", None)
again = prerequisites()
print("control" if again else "control-FAILED-no-reason-reported")
if not first and again:
    sys.exit(0)
sys.exit(1)
' 2>&1) || fail "api vault check: $vault"
echo "$vault" | grep -qx "configured" \
  || fail "M3's vault is not configured in the running api: $vault"
echo "$vault" | grep -qx "control" \
  || fail "the vault check cannot fail: with OAF_MASTER_KEY_DIR removed it reported no reason: $vault"
echo "smoke: ok M3's vault is configured and its volume writable; absent the setting the same read is None"
else
  echo "smoke: NOT RUN M3 vault check (the pinned api has no master_key_dir; it runs once release.yaml pins one that does)"
fi
seen=$(dc exec -T api ls -A /run/oaf/secrets 2>&1) || fail "listing the api's secrets: $seen"
# Four files, and still an EXACT list: `oaf_app.password` is the process's own login,
# `oaf_vault_service.password` is M3's, which it needs to open the vault's second engine
# (OpenAgenticFramework#173), `oaf_notify.password` is the login installation keys are read
# through, which sealing a TOTP seed needs (oaf-api#281), and `oaf_admission.password` is the
# login the admission cache reads M1's and M2's outboxes on (OpenAgenticFramework#339). Sorted, because `ls -A` order is not a promise. A fourth file here is this check
# failing, which is the point of comparing the whole listing rather than grepping for what should
# be present.
sorted_seen=$(printf '%s\n' "$seen" | tr ' ' '\n' | sed '/^$/d' | sort | paste -sd, -)
[ "$sorted_seen" = "oaf_admission.password,oaf_app.password,oaf_notify.password,oaf_vault_service.password" ] \
  || fail "api sees secret files other than its own four: $sorted_seen"
# Each mount must itself be read-only (the files' 0400 mode alone would not show it), and each is
# checked: reading only the first would pass a writable second one.
for f in oaf_admission.password oaf_app.password oaf_notify.password oaf_vault_service.password; do
  mnt=$(dc exec -T api sh -c "awk '\$5 == \"/run/oaf/secrets/$f\" {print \$6}' /proc/self/mountinfo" 2>&1) \
    || fail "reading the api's mounts for $f: $mnt"
  case ",$mnt," in *,ro,*) ;; *) fail "api's $f is not mounted read-only (options: $mnt)" ;; esac
done
# The master-key volume is the one mount that must NOT be read-only: the api process creates each
# key file and writes the sealed backups into it, so read-only here is the vault failing to work.
kmnt=$(dc exec -T api sh -c "awk '\$5 == \"/run/oaf/master-keys\" {print \$6}' /proc/self/mountinfo" 2>&1) \
  || fail "reading the api's master-key mount: $kmnt"
[ -n "$kmnt" ] || fail "the api has no mount at /run/oaf/master-keys"
case ",$kmnt," in *,ro,*) fail "the master-key volume is mounted read-only (options: $kmnt)" ;; esac
echo "smoke: ok api sees only its own four password files, each read-only"

# The setup link (M17 first-boot) is asserted once the pinned api ships oaf-admin.
if dc exec -T api sh -c 'command -v oaf-admin' >/dev/null 2>&1; then
  dc logs --no-color 2>&1 | grep -q 'Setup link (valid 24 hours):' || fail "no setup link in the logs"
  setup=$(curl -fsS --max-time 5 "http://127.0.0.1:${API_PORT}/v1/setup" 2>&1) || fail "GET /v1/setup: $setup"
  printf '%s' "$setup" | python3 -I -c 'import json,sys; sys.exit(0 if json.load(sys.stdin).get("open") is True else 1)' \
    || fail "GET /v1/setup is not open"
  echo "smoke: ok setup link and GET /v1/setup open"
else
  echo "smoke: NOT RUN setup link (the pinned api has no oaf-admin yet)"
fi

# A second up on the same volumes: bootstrap takes its "already bootstrapped" path, the
# generated passwords are reused, and the stack comes back.
"$TO" "$DOWN_TIMEOUT_S" docker compose -p "$PROJECT" "${files[@]}" down >/dev/null 2>&1 || fail "stopping for the second up"
# `down` removed the networks, so another project can take this run's subnets before they are
# recreated; one fresh pick and retry covers that, and anything else fails as before.
#
# `--wait`, and this is the one call site in this repository that has it (#262). `up -d` returns 0
# once the containers are created, so it cannot see a one-shot that nothing waits for: that is the
# shape of #259, which this repository shipped and oaf-api's install tests found. `--wait` holds
# until every service is running or healthy and reads a one-shot's exit as a failure unless some
# service declared it a completion dependency, so it answers the question the documentation's first
# command actually asks. It is here rather than on the first up because by this point the ports are
# settled and the images are local, so the host causes that the first up has to repick for are
# mostly behind us -- not all of them: a subnet retaken between the `down` above and this `up` is a
# host cause, and it is the one the branch below retries for by name. And because the shape is a
# property of the generated file, which the second up brings up just as surely as the first. `scripts/check_up_wait.sh` is the control that this flag
# can still fail; it runs in the same CI job, before this script.
if ! up_out=$("$TO" "$UP_TIMEOUT_S" docker compose -p "$PROJECT" "${files[@]}" up --wait 2>&1); then
  if [ "${OAF_SMOKE_FREE_PORTS:-0}" = 1 ] && echo "$up_out" | grep -qiE 'pool overlaps|overlaps with other'; then
    echo "subnet clash on the second up; retrying with new subnets"
    "$TO" "$DOWN_TIMEOUT_S" docker compose -p "$PROJECT" "${files[@]}" down >/dev/null 2>&1 || true
    pick_subnets || fail "could not pick free subnets inside 172.28.0.0/16"
    up_out=$("$TO" "$UP_TIMEOUT_S" docker compose -p "$PROJECT" "${files[@]}" up --wait 2>&1) \
      || { echo "$up_out" | tail -20; logs_safe | tail -60; fail "second docker compose up"; }
  else
    echo "$up_out" | tail -20; logs_safe | tail -60; fail "second docker compose up"
  fi
fi
dc logs --no-color bootstrap 2>&1 | grep -q 'already bootstrapped and complete' \
  || { logs_safe bootstrap | tail -20; fail "second up did not take bootstrap's already-bootstrapped path"; }
echo "smoke: ok second up: bootstrap found the install complete"
wait_ready "second up"
internal_ready "second up"

# The thin slice's line (S9): the run path is up and wired. Both halves have to be in the stack --
# the orchestrator, which claims a run and asks the runner for its box, and the broker, which
# carries the box's model call out -- and each is asked from inside the runner, the one service
# that calls both, and which must itself reach the container engine: the Docker API answers its
# /_ping on the mounted socket (the group the runner took from it at start), the orchestrator's run
# API answers /healthz, its internal listener accepts a
# connection, and the broker's control listener answers /healthz and refuses an unauthenticated
# `open` with 401. The worker has no listener, so it is asked whether it is still running.
#
# The agent run itself -- setup, a provider, a published agent, a question answered in a box --
# needs the setup screens' two-factor drive, so it is the `agent_slice` E2E (scripts/first_run.sh
# with OAF_FIRSTRUN_SUITE=agent_slice), which CI runs in the first-run job, not this script.
# `exec` runs as the service's `user`, which for the runner is root until its start step drops it
# (OpenAgenticFramework#518), and root reaches the socket whatever its group. So each probe that
# speaks for the runner first takes the credentials of the runner's own process, PID 1 -- its uid,
# its primary group and exactly its supplementary groups, read from /proc/1/status -- and refuses
# if that process is still root. A service with no `user:` execs as the image user, which cannot
# change identity; the probe then runs only if it already IS the runner process's identity. A probe as root would pass on an install that cannot start a box.
AS_RUNNER='
import os
_st = dict(l.split(":", 1) for l in open("/proc/1/status") if ":" in l)
_uid, _gid = int(_st["Uid"].split()[0]), int(_st["Gid"].split()[0])
if _uid == 0:
    print("the runner process (PID 1) is root, so a probe as it proves nothing"); raise SystemExit(0)
_groups = sorted(int(g) for g in _st["Groups"].split())
if os.geteuid() == 0:
    os.setgroups(_groups); os.setgid(_gid); os.setuid(_uid)
elif (os.getuid(), os.getgid(), sorted(os.getgroups())) != (_uid, _gid, _groups):
    # Not root, so it cannot take them: an exec as another identity would answer for that one.
    print("this probe runs neither as root nor as the runner process (PID 1)"); raise SystemExit(0)
'
svcs=$(dc config --services 2>&1) || fail "listing services: $svcs"
missing_run_path=""
for s in orchestrator orchestrator-worker broker; do
  printf '%s\n' "$svcs" | grep -qx "$s" || missing_run_path="${missing_run_path:+$missing_run_path and }$s"
done
if [ -n "$missing_run_path" ]; then
  echo "smoke: NOT RUN agent run path (this release runs no $missing_run_path; release.yaml says why)"
else
  start=$SECONDS i=0 out=""
  while [ "$i" -lt "$MAX_ITER" ] && [ $((SECONDS - start)) -lt "$DEADLINE_S" ]; do
    i=$((i + 1))
    if out=$("$TO" 30 docker compose -p "$PROJECT" "${files[@]}" exec -T runner python -c "$AS_RUNNER"'
import os, socket, sys, urllib.error, urllib.request
def status(url, data=None):
    req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code
control = os.environ["OAF_BROKER_CONTROL_URL"].rstrip("/")
def docker_ping():
    import http.client, socket as s
    class Unix(http.client.HTTPConnection):
        def connect(self):
            self.sock = s.socket(s.AF_UNIX, s.SOCK_STREAM); self.sock.settimeout(3)
            self.sock.connect("/var/run/docker.sock")
    try:
        c = Unix("docker"); c.request("GET", "/_ping"); return c.getresponse().status
    except OSError:
        return None
checks = {
    "the runner reaches the Docker API": docker_ping() == 200,
    "orchestrator /healthz": status("http://orchestrator:8003/healthz") == 200,
    "broker /healthz": status(control + "/healthz") == 200,
    "broker refuses an unauthenticated open": status(control + "/internal/open", b"{}") == 401,
}
try:
    socket.create_connection(("orchestrator", 9000), timeout=3).close()
    checks["orchestrator internal listener"] = True
except OSError:
    checks["orchestrator internal listener"] = False
bad = [k for k, ok in checks.items() if not ok]
print("wired" if not bad else "not yet: " + ", ".join(bad))
' 2>&1) && [ "$out" = wired ]; then
      break
    fi
    sleep 2
  done
  [ "$out" = wired ] || { dc ps -a 2>&1; logs_safe orchestrator orchestrator-worker broker runner | tail -120; fail "agent run path: ${out:-no answer}"; }
  state=$(dc ps -a --format '{{.State}}' orchestrator-worker 2>/dev/null | head -1)
  [ "$state" = running ] || { logs_safe orchestrator-worker | tail -60; fail "orchestrator-worker is ${state:-absent}, not running"; }
  echo "smoke: ok agent run path up (the Docker API, the orchestrator, its worker and the broker, asked from the runner after ${i} polls; the run itself is the agent_slice E2E)"
fi

# A box starts on this plain install (OpenAgenticFramework#518): with the runner's own credentials,
# PID 1's, a container is created from the runner check's test image with no network, started, run
# to exit 0 and removed -- the Docker calls a box start makes, from the identity that makes them.
# The issue's symptom is checked as well: the runner's log must not carry its event stream to the
# engine failing, which is what an install whose runner cannot use the socket prints for ever.
if ! printf '%s\n' "$svcs" | grep -qx runner; then
  echo "smoke: NOT RUN a box starts on a plain install (this release runs no runner)"
else
  box_out=$("$TO" 90 docker compose -p "$PROJECT" "${files[@]}" exec -T -e OAF_SMOKE_BOX="${PROJECT}-box" runner \
    python -c "$AS_RUNNER"'
import http.client, json, socket
class Unix(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); self.sock.settimeout(60)
        self.sock.connect("/var/run/docker.sock")
def call(method, path, body=None):
    c = Unix("docker")
    c.request(method, path, body=None if body is None else json.dumps(body),
              headers={"Content-Type": "application/json"})
    r = c.getresponse(); data = r.read()
    return r.status, (json.loads(data) if data.strip() else None)
image = os.environ.get("OAF_RUNNER_CHECK_IMAGE")
if not image:
    print("no OAF_RUNNER_CHECK_IMAGE on the runner, so there is no test image to start"); raise SystemExit(0)
name = os.environ["OAF_SMOKE_BOX"]
try:
    st, made = call("POST", "/containers/create?name=" + name,
                    {"Image": image, "Cmd": ["true"], "HostConfig": {"NetworkMode": "none"}})
    if st != 201:
        print(f"create answered {st}: {made}"); raise SystemExit(0)
    cid = made["Id"]
    st, _ = call("POST", f"/containers/{cid}/start")
    if st != 204:
        print(f"start answered {st}"); raise SystemExit(0)
    st, done = call("POST", f"/containers/{cid}/wait")
    print("box ok" if st == 200 and done.get("StatusCode") == 0 else f"wait answered {st}: {done}")
except OSError as e:
    print(f"the socket refused the runner: {e}")
finally:
    try:
        call("DELETE", f"/containers/{name}?force=1")
    except OSError:
        pass
' 2>&1)
  [ "$box_out" = "box ok" ] || { logs_safe runner | tail -60; fail "a box start as the runner: ${box_out:-no answer}"; }
  dc logs --no-color runner 2>&1 | grep -E '(box event stream|sweeper pass) failed: ConnectError' | tail -5 | grep . \
    && fail "the runner cannot use the engine socket (the lines above), although a box started as it"
  dc logs --no-color runner 2>&1 | grep -q 'runner start: uid ' \
    || { logs_safe runner | tail -40; fail "the runner did not log its start step (gen_compose.py RUNNER_START)"; }
  echo "smoke: ok a box starts on a plain install (created, run and removed with the runner's own credentials; no OAF_DOCKER_GID, no first_run.sh)"
fi
echo "smoke: ok"

# Slice 2's line (S18): an agent with tools edits a repository in its box and opens a pull
# request. Like the thin slice's run it needs the setup screens' two-factor drive, and it needs the
# model and GitHub stubs, so it is the repo slice E2E on a fresh install of its own rather than a
# step against this stack, which is torn down first. It runs whenever the release has the pieces
# (the run path's three services and an engine version with a git checkout); NOT RUN only when one
# is absent, or when OAF_SMOKE_REPO_SLICE=0 hands it to another job, and the line says which.
repo_missing=""
for s in orchestrator orchestrator-worker broker; do
  printf '%s\n' "$svcs" | grep -qx "$s" || repo_missing="${repo_missing:+$repo_missing and }$s"
done
git_engine=$(python3 -I -c '
import sys
sys.path.insert(0, "scripts")
from gen_compose import load
print("yes" if any(e.get("needs_git_checkout") for e in load("release.yaml").get("engines") or []) else "no")
' 2>&1) || fail "reading the release's engines: $git_engine"
[ "$git_engine" = yes ] || repo_missing="${repo_missing:+$repo_missing and }an engine version with a git checkout"
if [ -n "$repo_missing" ]; then
  echo "smoke: NOT RUN agent opened a pull request (this release has no $repo_missing)"
elif [ "${OAF_SMOKE_REPO_SLICE:-1}" = 0 ]; then
  echo "smoke: NOT RUN agent opened a pull request (OAF_SMOKE_REPO_SLICE=0: CI job \"E2E (repo slice)\" runs it)"
else
  cleanup
  OAF_FIRSTRUN_SUITE=repo_slice OAF_FIRSTRUN_PROJECT="${PROJECT}-repo" scripts/first_run.sh \
    || fail "the repo slice E2E (scripts/first_run.sh, OAF_FIRSTRUN_SUITE=repo_slice)"
  echo "smoke: agent opened a pull request"
fi

# Phase 2 Task 11's line: a diagnostic run (`emit_log`, `brokered_call`, `succeed`) on a clean
# install ends `succeeded` within 60 s, its brokered call reaching the diag-sink with the key only
# the broker holds, and the event latency p95 printed. Like the slices' runs it needs the setup
# screens' two-factor drive -- now through step 6, the runner check -- so it is the `diagnostic`
# E2E on a fresh install of its own (scripts/first_run.sh, OAF_FIRSTRUN_SUITE=diagnostic). The same
# E2E then fires a header-key webhook trigger through the gateway's /v1/hooks and requires its run
# to succeed, so it needs oaf-triggers as well. NOT RUN only when the release lacks a piece it
# needs, or when OAF_SMOKE_DIAGNOSTIC=0 hands it to another job, and the line says which.
diag_missing=""
for s in orchestrator orchestrator-worker broker pull-box-diagnostic triggers; do
  printf '%s\n' "$svcs" | grep -qx "$s" || diag_missing="${diag_missing:+$diag_missing and }$s"
done
if [ -n "$diag_missing" ]; then
  echo "smoke: NOT RUN diagnostic run succeeded (this release has no $diag_missing)"
elif [ "${OAF_SMOKE_DIAGNOSTIC:-1}" = 0 ]; then
  echo "smoke: NOT RUN diagnostic run succeeded (OAF_SMOKE_DIAGNOSTIC=0)"
else
  cleanup
  OAF_FIRSTRUN_SUITE=diagnostic OAF_FIRSTRUN_PROJECT="${PROJECT}-diag" scripts/first_run.sh \
    || fail "the diagnostic run E2E (scripts/first_run.sh, OAF_FIRSTRUN_SUITE=diagnostic)"
  echo "smoke: diagnostic run succeeded; header-key webhook run succeeded"
fi
