#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# The release gate's cleanup backstop (.github/workflows/release-gate.yml, after a killed job).
#
#   scripts/gate_cleanup.sh <smoke project> <created file>
#
# Tears down the smoke's own project, then ONLY the projects scripts/gate_admin.py recorded in
# <created file> as created by this run -- and of those only <smoke project>-drill and
# <smoke project>-upgrade. A name the guard refused is never recorded; a foreign name that reached
# the file anyway is skipped, never torn down. For each it removes the containers the gate
# labelled, the compose project with its volumes, and the maintenance network the 127.0.0.1
# override adds (compose.yaml alone does not name it, so `down` would leave it).
set -u
smoke="$1"
created="$2"
timeout 120 docker compose -p "$smoke" -f compose.yaml down -v --remove-orphans \
  || echo "WARN: cleanup of $smoke failed" >&2
[ -f "$created" ] || exit 0
sort -u "$created" | while IFS= read -r p; do
  case "$p" in "$smoke-drill"|"$smoke-upgrade") ;; *) echo "skipped $p: not this run's"; continue ;; esac
  ids=$(docker ps -aq --filter "label=oaf.gate.project=$p")
  # shellcheck disable=SC2086
  [ -z "$ids" ] || docker rm -f $ids >/dev/null || true
  timeout 120 docker compose -p "$p" -f compose.yaml down -v --remove-orphans \
    || echo "WARN: cleanup of $p failed" >&2
  # Networks of the project no compose.yaml names (the upgrade line's previous first run adds its
  # provider stub's), by the project label.
  for n in $(docker network ls -q --filter "label=com.docker.compose.project=$p"); do
    docker network rm "$n" >/dev/null || echo "WARN: could not remove network $n" >&2
  done
  net="${p}_oaf-maintenance"
  if [ -n "$(docker network ls -q --filter "name=^${net}\$")" ]; then
    docker network rm "$net" >/dev/null || echo "WARN: could not remove network $net" >&2
  fi
done
rm -f "$created"
