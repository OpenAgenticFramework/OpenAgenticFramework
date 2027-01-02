#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians
#
# One whole scheduled backup on a live Compose install, without restarting anything (#260).
#
#     cd <the folder that holds compose.yaml> && /path/to/scripts/scheduled_backup.sh
#
# It opens a maintenance session, runs scripts/backup_to_spaces.sh in it, and closes the session
# when that ends, fails or is stopped (HUP, INT, TERM). docs/operations/backup-restore.md ("Scheduled backups") says how to schedule it.
#
# Postgres is reached at its own address on the install's internal network, which a Linux host can
# reach without a published port. Publishing one recreates the container, and that ended every run
# that was writing at the time. Nothing here changes a container or a network of the install.
#
# It runs on the host, as the operator (ADR 0010 point 7a): no service and no container is given the
# oaf_maint password.
#
# Environment:
#   OAF_MAINT_PASSWORD    required: the oaf_maint password, for this one command.
#   OAF_SESSION_ROOT      default $HOME. Where the private folder with the copied keys is made. The
#                         folder is new for each run, 0700, and removed at the end.
#   plus everything scripts/backup_to_spaces.sh reads (OAF_BACKUP_SPACES_BUCKET, AWS_..., ...), and
#   the install's own compose settings, as for any `docker compose` command in that folder.
#
# Every refusal is one `backup.<reason>` line and a non-zero exit:
#   backup.maint_password_not_set    OAF_MAINT_PASSWORD is unset or empty
#   backup.maint_password_unusable   it has a character that cannot go in a connection URL as it is
#   backup.postgres_not_running      compose names no running postgres container here
#   backup.postgres_not_reachable    this host cannot open a connection to its address
#   backup.session_copy_failed       the keys, the vault password or the files could not be copied
#   and every refusal of scripts/backup_to_spaces.sh.

set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

refuse() {
  local code=$1
  shift
  printf 'backup refused: %s: %s\n' "$code" "$*" >&2
  exit 1
}

password=${OAF_MAINT_PASSWORD:-}
unset OAF_MAINT_PASSWORD # the docker commands below have no use for it
[ -n "$password" ] || refuse backup.maint_password_not_set \
  "set OAF_MAINT_PASSWORD in this one command's environment, never on a command line."
case $password in
  *[!A-Za-z0-9._~-]*) refuse backup.maint_password_unusable \
    "OAF_MAINT_PASSWORD has a character other than letters, digits and . _ ~ -. The one bootstrap" \
    "printed has none, so check for a stray quote or newline." ;;
esac

container=$(docker compose ps -q postgres) || container=''
[ -n "$container" ] || refuse backup.postgres_not_running \
  "'docker compose ps -q postgres' names no container. Run this from the folder that holds the" \
  "install's compose.yaml, with the install's own settings."

inspect() {
  docker inspect "$container" --format "$1" || refuse backup.postgres_not_running \
    "the postgres container went away while it was being looked at. Run this again."
}
project=$(inspect '{{index .Config.Labels "com.docker.compose.project"}}')
image=$(inspect '{{.Config.Image}}')
address=$(inspect '{{range .NetworkSettings.Networks}}{{println .IPAddress}}{{end}}' | sed '/^$/d' | head -n 1)
[ -n "$project" ] && [ -n "$image" ] && [ -n "$address" ] || refuse backup.postgres_not_running \
  "the postgres container has no compose project, image or network address."

# Asked before the keys leave their volume.
timeout 10 bash -c 'exec 3<>"/dev/tcp/$1/5432"' _ "$address" 2>/dev/null \
  || refuse backup.postgres_not_reachable \
    "no connection to Postgres at $address:5432. A host reaches a container's address only on Linux" \
    "with Docker running as root. Elsewhere, use the published port in backup-restore.md."

child=''
session=$(mktemp -d "${OAF_SESSION_ROOT:-$HOME}/oaf-maintenance.XXXXXXXX")
close_session() {
  trap '' HUP INT TERM # a second signal would end this before the folder is gone
  if [ -n "$child" ]; then
    kill -TERM -- "-$child" 2>/dev/null || true
    for _ in {1..50}; do # 10 seconds to stop by itself
      kill -0 -- "-$child" 2>/dev/null || break
      sleep 0.2
    done
    kill -KILL -- "-$child" 2>/dev/null || true
  fi
  rm -rf "$session"
}
trap close_session EXIT
# In the background and waited for: bash runs a trap only once a foreground command has ended, so a
# signal to this script alone would leave the copied keys on disk for as long as an upload hangs.
# `set -m` gives the command a process group of its own, so stopping it stops what it started too.
set -m
run() {
  "$@" &
  child=$!
  local status=0
  wait "$child" || status=$?
  child=''
  return "$status"
}
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# Step 3 of "Open a maintenance session": read-only mounts, no network. `--init`, or the shell in it
# would be process 1 and ignore the signal that stops this script. What it copied is given to this
# user also when it is cut short, or this user could not delete it.
run docker run --rm --init --network none \
  -v "${project}_oaf-master-keys":/src/keys:ro -v "${project}_oaf-secrets":/src/secrets:ro \
  -v "${project}_oaf-files":/src/files:ro -v "$session":/out --entrypoint sh "$image" -c '
    set -eu; umask 077; owner=$1; copy=""
    mkdir /out/keys /out/files; : > /out/vault-service.password
    give() {
      [ -z "$copy" ] || { kill "$copy" 2>/dev/null || true; wait "$copy" 2>/dev/null || true; }
      chown -R "$owner" /out/keys /out/files /out/vault-service.password
      chmod 0700 /out/keys /out/files
    }
    trap give EXIT; trap "exit 143" TERM
    cp -a /src/keys/. /out/keys/ & copy=$!; wait "$copy"
    cp -a /src/files/. /out/files/ & copy=$!; wait "$copy"
    cat /src/secrets/oaf_vault_service.password > /out/vault-service.password' sh "$(id -u):$(id -g)" \
  || refuse backup.session_copy_failed \
    "the one-shot container that copies the master keys, the vault password and the stored files" \
    "failed. Nothing was dumped."

export OAF_DATABASE_HOST="$address" OAF_DATABASE_PORT=5432 OAF_DATABASE_NAME=oaf
export OAF_MASTER_KEY_DIR="$session/keys" OAF_FILES_DIR="$session/files"
export OAF_VAULT_SERVICE_PASSWORD_FILE="$session/vault-service.password"
export OAF_MAINT_URL="postgresql://oaf_maint:$password@$address:5432/oaf"
run sh "$here/backup_to_spaces.sh"
