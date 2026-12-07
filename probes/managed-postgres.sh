#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# Probe: can a Postgres whose admin is NOT a superuser hold the roles the tenant wall needs?
# Evidence for ADR 0012 (first DigitalOcean install) and ADR 0014 (tenant isolation).
#
#   PROBE_TARGET=local (default)  postgres:16 in docker; the admin login `doadmin` gets the
#                                 attributes DigitalOcean gives its admin: NOSUPERUSER CREATEROLE
#                                 CREATEDB REPLICATION BYPASSRLS. Costs nothing; run it first.
#   PROBE_TARGET=do               the smallest DigitalOcean managed Postgres 16. Billed hourly;
#                                 needs `doctl` signed in. Destroyed on every exit path.
#   PROBE_FORCE_FAIL=bypassrls    negative control: oaf_fleet is created without BYPASSRLS, so
#                                 its line must print FAIL and the script must exit non-zero.
#
# Every check prints PASS or FAIL. A check that could not run prints NOT RUN, which also fails.
set -u
cd "$(dirname "$0")"
TARGET=${PROBE_TARGET:-local}
FORCE=${PROBE_FORCE_FAIL:-}
case "$TARGET" in local|do) ;; *) echo "unknown PROBE_TARGET=$TARGET (local or do)" >&2; exit 2 ;; esac
case "$FORCE" in ''|bypassrls) ;; *) echo "unknown PROBE_FORCE_FAIL=$FORCE (only bypassrls)" >&2; exit 2 ;; esac
STAMP=$(date -u +%Y%m%d-%H%M%S)
NAME=oaf-probe-$STAMP
NET=$NAME-net
IMG=postgres:16
OUT=results/$(date -u +%F)-managed-postgres-$TARGET${FORCE:+-nc-$FORCE}.txt
# The tenant-isolation spike is kept in the maintainers' private notes and is not published,
# so it is not in this repository. Point SUITE_DIR at a checkout of it to run this probe.
SUITE_DIR="${SUITE_DIR:-$(cd ../spikes/tenant-isolation 2>/dev/null && pwd)}"
if [ ! -f "$SUITE_DIR/measure.py" ]; then
  echo "NOT RUN: the tenant-isolation spike is not available." >&2
  echo "         It is kept in the maintainers' private notes and is not published." >&2
  echo "         Set SUITE_DIR to a directory holding measure.py and requirements.txt." >&2
  exit 1
fi
fails=0
CLUSTER_ID=
CREATE_SENT=
FINISHED=

# fd 3 keeps the terminal: if tee is killed along with us, cleanup's verdict must still be seen.
exec 3>&2
exec > >(tee -i "$OUT") 2>&1
echo "probe target=$TARGET force_fail=${FORCE:-none} at $STAMP"

say() { echo "$1" >&3; echo "$1" >> "$OUT"; }  # the terminal and the result file, not through tee

# Runs once, on EXIT. INT and TERM only set the exit status and leave through EXIT.
cleanup() {
  local rc=$?
  trap '' PIPE INT TERM HUP  # neither a dead tee nor a second Ctrl-C may stop the cleanup half-way
  [ "$TARGET" = do ] && say "destroying $NAME (up to 3 minutes); do not interrupt"
  [ -n "$FINISHED" ] || [ "$rc" != 0 ] || rc=1  # interrupted before the summary: never exit 0
  docker ps -aq --filter "label=oaf-probe=$NAME" | xargs -r docker rm -f >/dev/null 2>&1
  if [ "$TARGET" = do ]; then
    # Look the cluster up by name too: a create that succeeded but whose ID could not be read, or
    # one interrupted after the request was sent, must still be destroyed. Such a cluster may take
    # a moment to appear in the list, so keep looking for a minute before deciding there is none.
    local ids= tries=1
    [ -z "$CLUSTER_ID" ] && [ -n "$CREATE_SENT" ] && tries=12
    for _ in $(seq 1 "$tries"); do
      ids=$( { echo "$CLUSTER_ID"; timeout 30 doctl databases list -o json 2>/dev/null \
        | jq -r --arg n "$NAME" '.[]? | select(.name == $n) | .id'; } | grep . | sort -u)
      [ -n "$ids" ] && break
      [ "$tries" -gt 1 ] && sleep 5
    done
    for id in $ids; do timeout 30 doctl databases delete "$id" --force >/dev/null 2>&1; done
    local left=unknown
    for _ in $(seq 1 24); do  # deletion is asynchronous: wait up to 2 minutes for it to show
      if left=$(timeout 30 doctl databases list -o json 2>/dev/null | jq -r --arg n "$NAME" '[.[]? | select(.name == $n)] | length'); then
        [ "$left" = 0 ] && break
      fi
      sleep 5
    done
    if [ "$left" != 0 ]; then
      say "CLUSTER NOT DESTROYED: $NAME ($left left, or the list could not be read): delete it by hand (timeout 30 doctl databases list)"; rc=1
    elif [ -n "$ids" ]; then
      say "cluster destroyed"
    else
      say "no cluster was created"
    fi
  else
    docker rm -f "$NAME-pg" >/dev/null 2>&1
    for _ in $(seq 1 15); do  # a --rm container stopped by the interrupt may still be going away
      docker ps -a --format '{{.Names}}' | grep -q "^$NAME" || break
      sleep 1
    done
    docker network rm "$NET" >/dev/null 2>&1
    if docker ps -a --format '{{.Names}}' | grep -q "^$NAME"; then
      say "CONTAINER NOT REMOVED: $(docker ps -a --format '{{.Names}}' | grep "^$NAME" | tr '\n' ' ')"; rc=1
    elif docker network ls --format '{{.Name}}' | grep -qx "$NET"; then
      say "NETWORK NOT REMOVED: $NET"; rc=1
    else
      say "container removed"
    fi
  fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# ---------------------------------------------------------------- bring up the target
if [ "$TARGET" = local ]; then
  ADMIN=doadmin ADMIN_PW=probe-admin ADMIN_DB=postgres PGPORT_=5432 DOCKNET=$NET SSL=disable
  docker network create "$NET" >/dev/null
  docker run --label "oaf-probe=$NAME" -d --name "$NAME-pg" --network "$NET" -e POSTGRES_PASSWORD=probe-super "$IMG" >/dev/null
  HOST=$NAME-pg
  for _ in $(seq 1 60); do docker exec "$NAME-pg" pg_isready -h localhost -U postgres -q 2>/dev/null && break; sleep 1; done
  docker exec "$NAME-pg" psql -U postgres -qc \
    "CREATE ROLE doadmin LOGIN PASSWORD '$ADMIN_PW' NOSUPERUSER CREATEROLE CREATEDB REPLICATION BYPASSRLS" \
    || { echo "NOT RUN: could not create the local admin"; exit 1; }
elif [ "$TARGET" = do ]; then
  CREATE_SENT=1
  CLUSTER_ID=$(doctl databases create "$NAME" --engine pg --version 16 --size db-s-1vcpu-1gb \
    --num-nodes 1 --wait -o json | jq -r '(if type == "array" then .[0] else . end).id // empty')
  [ -n "$CLUSTER_ID" ] || { echo "NOT RUN: cluster create failed"; exit 1; }
  read -r HOST PGPORT_ ADMIN ADMIN_PW < <(doctl databases connection "$CLUSTER_ID" -o json \
    | jq -r '"\(.host) \(.port) \(.user) \(.password)"')
  [ -n "$ADMIN_PW" ] || { echo "NOT RUN: no connection details for $CLUSTER_ID"; exit 1; }
  DOCKNET=bridge SSL=require ADMIN_DB=defaultdb
fi

# psql as the admin; $1 = database, rest = psql arguments
q() {
  local db=$1; shift
  docker run --label "oaf-probe=$NAME" --rm -i --network "$DOCKNET" -e PGPASSWORD="$ADMIN_PW" -e PGSSLMODE="$SSL" \
    -e PGOPTIONS="-c client_min_messages=warning" "$IMG" \
    psql -X -q -v ON_ERROR_STOP=1 -h "$HOST" -p "$PGPORT_" -U "$ADMIN" -d "$db" "$@"
}
# psql as another login
qas() {
  local user=$1 pw=$2 db=$3; shift 3
  docker run --label "oaf-probe=$NAME" --rm -i --network "$DOCKNET" -e PGPASSWORD="$pw" -e PGSSLMODE="$SSL" \
    -e PGOPTIONS="-c client_min_messages=warning" "$IMG" \
    psql -X -q -v ON_ERROR_STOP=1 -h "$HOST" -p "$PGPORT_" -U "$user" -d "$db" "$@"
}
line() {  # $1 = check name, $2 = 0 for pass, $3 = detail
  if [ "$2" = 0 ]; then echo "PASS $1"; else echo "FAIL $1: $3"; fails=$((fails+1)); fi
}
# $1 = name, $2 = expected output, rest = command; PASS only when the output equals $2
expect() {
  local name=$1 want=$2; shift 2
  local got; got=$("$@" 2>&1 | tr -d '[:space:]')
  if [ "$got" = "$want" ]; then line "$name" 0; else line "$name" 1 "want '$want', got '${got:0:200}'"; fi
}

DBN=oaf_probe
echo "INFO admin=$ADMIN attributes: $(q "$ADMIN_DB" -At -c "SELECT format('super=%s createrole=%s createdb=%s replication=%s bypassrls=%s', rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls) || ' createrole_self_grant=' || coalesce(nullif(current_setting('createrole_self_grant', true), ''), '(empty)') FROM pg_roles WHERE rolname = current_user" 2>&1)"

# ---------------------------------------------------------------- role checks
expect roles.login_role t q "$ADMIN_DB" -At -c \
  "CREATE ROLE oaf_probe_app LOGIN PASSWORD 'probe-app' NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB; SELECT rolcanlogin FROM pg_roles WHERE rolname='oaf_probe_app'"
expect roles.nologin_role f q "$ADMIN_DB" -At -c \
  "CREATE ROLE oaf_probe_owner NOLOGIN NOSUPERUSER; SELECT rolcanlogin FROM pg_roles WHERE rolname='oaf_probe_owner'"
bypass=BYPASSRLS; [ "$FORCE" = bypassrls ] && bypass=
expect roles.bypassrls_role t q "$ADMIN_DB" -At -c \
  "CREATE ROLE oaf_fleet NOLOGIN NOSUPERUSER $bypass; SELECT rolbypassrls FROM pg_roles WHERE rolname='oaf_fleet'"
expect roles.app_nobypassrls f q "$ADMIN_DB" -At -c \
  "ALTER ROLE oaf_probe_app NOBYPASSRLS; SELECT rolbypassrls FROM pg_roles WHERE rolname='oaf_probe_app'"

# A database owned by the NOLOGIN owner role; the admin needs SET on that role to act for it.
expect roles.admin_can_act_as_owner ok q "$ADMIN_DB" -At -c \
  "GRANT oaf_probe_owner TO $ADMIN WITH SET TRUE, INHERIT TRUE" -c "CREATE DATABASE $DBN OWNER oaf_probe_owner" -c "SELECT 'ok'"

expect roles.definer_owned_by_non_superuser oaf_probe_owner:false q "$DBN" -At -c "
  SET ROLE oaf_probe_owner;
  CREATE SCHEMA oaf;
  CREATE TABLE oaf.items (tenant uuid NOT NULL, body text);
  CREATE FUNCTION oaf.current_tenant() RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog AS \$\$ SELECT nullif(current_setting('app.tenant_id', true), '')::uuid \$\$;
  RESET ROLE;
  SELECT r.rolname || ':' || r.rolsuper FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner
   WHERE p.proname = 'current_tenant'"

expect roles.force_rls_setup seeded q "$DBN" -At -c "
  SET ROLE oaf_probe_owner;
  ALTER TABLE oaf.items ENABLE ROW LEVEL SECURITY;
  ALTER TABLE oaf.items FORCE ROW LEVEL SECURITY;
  CREATE POLICY tenant_wall ON oaf.items USING (tenant = (SELECT oaf.current_tenant()));
  GRANT USAGE ON SCHEMA oaf TO oaf_probe_app;
  GRANT SELECT ON oaf.items TO oaf_probe_app;
  GRANT EXECUTE ON FUNCTION oaf.current_tenant() TO oaf_probe_app;
  RESET ROLE;
  INSERT INTO oaf.items VALUES ('00000000-0000-0000-0000-00000000000a', 'a'), ('00000000-0000-0000-0000-00000000000b', 'b');
  SELECT 'seeded'"
# re-run the visible half as the app login: tenant a sees 1 row, no tenant sees 0
got=$(qas oaf_probe_app probe-app "$DBN" -At -c \
  "SET app.tenant_id = '00000000-0000-0000-0000-00000000000a'; SELECT count(*) FROM oaf.items; RESET app.tenant_id; SELECT count(*) FROM oaf.items" 2>&1 | tr '\n' ':' )
[ "$got" = "1:0:" ] && line roles.force_rls_filters_app 0 || line roles.force_rls_filters_app 1 "want '1:0:', got '${got:0:200}'"

expect roles.revoke_public_temp_and_db f q "$DBN" -At -c "
  REVOKE ALL ON DATABASE $DBN FROM PUBLIC;
  GRANT CONNECT ON DATABASE $DBN TO oaf_probe_app;
  SELECT has_database_privilege('oaf_probe_app', '$DBN', 'TEMP')"
got=$(qas oaf_probe_app probe-app "$DBN" -At -c "CREATE TEMP TABLE t (x int)" 2>&1)
case "$got" in *"permission denied to create temporary tables"*) line roles.app_cannot_create_temp 0 ;; *) line roles.app_cannot_create_temp 1 "${got:0:200}" ;; esac

# oaf_maint: dump, restore into a new database, rename it.
expect roles.maint_role t q "$ADMIN_DB" -At -c \
  "CREATE ROLE oaf_maint LOGIN PASSWORD 'probe-maint' NOSUPERUSER CREATEDB BYPASSRLS NOCREATEROLE" \
  -c "GRANT oaf_probe_owner TO oaf_maint" -c "GRANT CONNECT ON DATABASE $DBN TO oaf_maint" \
  -c "SELECT rolbypassrls FROM pg_roles WHERE rolname='oaf_maint'"
got=$(docker run --label "oaf-probe=$NAME" --rm --network "$DOCKNET" -e PGPASSWORD=probe-maint -e PGSSLMODE="$SSL" "$IMG" sh -ec "
  pg_dump -h '$HOST' -p '$PGPORT_' -U oaf_maint -d $DBN --no-owner --no-privileges -f /tmp/d.sql
  psql -X -q -v ON_ERROR_STOP=1 -h '$HOST' -p '$PGPORT_' -U oaf_maint -d $ADMIN_DB -c 'CREATE DATABASE ${DBN}_restore'
  psql -X -q -v ON_ERROR_STOP=1 -h '$HOST' -p '$PGPORT_' -U oaf_maint -d ${DBN}_restore -f /tmp/d.sql
  psql -X -q -v ON_ERROR_STOP=1 -h '$HOST' -p '$PGPORT_' -U oaf_maint -d $ADMIN_DB -c 'ALTER DATABASE ${DBN}_restore RENAME TO ${DBN}_renamed'
  psql -X -q -At -h '$HOST' -p '$PGPORT_' -U oaf_maint -d ${DBN}_renamed -c 'SELECT count(*) FROM oaf.items'" 2>&1 | tail -1)
[ "$got" = 2 ] && line roles.maint_dump_restore_rename 0 || line roles.maint_dump_restore_rename 1 "want '2', got '${got:0:300}'"

# ---------------------------------------------------------------- the isolation suite, as the admin
# Postgres 16: a non-superuser admin must be able to SET ROLE to a role before it can make that role
# own a database or object. createrole_self_grant=set,inherit gives the admin that on every role it
# creates, which is the install step the product needs too (Task 5).
echo "--- tenant-isolation suite (measure.py --candidate rls --setup correct) as $ADMIN"
# Over the internet the overhead benchmark measures network delay, not the policy, so it is skipped
# on the managed target. The suite runs in the background under a name so that a time limit or an
# interrupt reaches the trap at once (bash defers traps while a foreground command runs) and the
# trap can stop the container before it destroys the cluster.
overhead=; [ "$TARGET" = do ] && overhead=--skip-overhead
SUITE_LOG=$(mktemp)
docker run --label "oaf-probe=$NAME" --rm --name "$NAME-suite" --network "$DOCKNET" -v "$SUITE_DIR:/spike:ro" -w /spike \
  -e PGHOST="$HOST" -e PGPORT="$PGPORT_" -e PGSUPERUSER="$ADMIN" -e PGSUPERPW="$ADMIN_PW" -e PGADMINDB="$ADMIN_DB" \
  -e PGSSLMODE="$SSL" -e PIP_DISABLE_PIP_VERSION_CHECK=1 \
  -e PGOPTIONS="-c createrole_self_grant=set,inherit" python:3.12-slim sh -c \
  "pip install -q --root-user-action=ignore -r requirements.txt >/dev/null && python -u measure.py --candidate rls --setup correct --requests 1000 $overhead" \
  > "$SUITE_LOG" 2>&1 &
wait $!
suite=$(cat "$SUITE_LOG"); rm -f "$SUITE_LOG"
printf '%s\n' "$suite" | grep -E '^\[(PASS|FAIL)\]|^RESULT|^OVERALL'
printf '%s\n' "$suite" | grep -q '^OVERALL:' || { echo "suite did not finish; its last lines:"; printf '%s\n' "$suite" | tail -15; }
printf '%s\n' "$suite" | grep -qx 'OVERALL: PASS' && line suite.isolation_as_admin 0 \
  || line suite.isolation_as_admin 1 "see the [FAIL] lines above"

echo "SUMMARY target=$TARGET failed=$fails"
FINISHED=1
[ "$fails" = 0 ]
