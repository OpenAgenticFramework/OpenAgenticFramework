#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# Run one phase 2 exit suite line (scripts/exit_checks.py LOCAL_SUITES) at the commit release.yaml
# pins, the way that repository's own CI job runs it, and print its one result line:
#
#   tests/exit/pinned_suite.sh E6-suite
#
# Why it exists: oaf-orchestrator, oaf-runner and oaf-triggers run `pytest -q` in CI, which names
# no passing test, so their logs cannot show that the test an exit line names ran and passed. This
# runs those tests by id with `-v -rA` on this host instead.
#
#   db       a throwaway Postgres 16 (container oaf-smoke-exit2pg-<pid>, 127.0.0.1 on a free port,
#            data on tmpfs), prepared by the repository's own scripts/db_setup.sh with the oaf-api
#            image its ci/oaf-api-image names at that commit, as its db-tests job does
#   docker   `-m docker` against this host's engine, as oaf-runner's box-tests job does; the git
#            box image is built here as oaf-probe-git:exit2-<pid> and removed afterwards
#
# Needs git with SSH access to the organization (the source and the kernel dependency), uv, docker,
# python3. Heavy (a database, boxes): the runner host, the build host or the self-hosted runner only. Everything
# it makes (a temporary directory, the container, the image) is removed on every exit path.
set -u
set -o pipefail
cd "$(dirname "$0")/../.."
ROOT=$PWD

label="${1:-}"
[ -n "$label" ] || { echo "usage: tests/exit/pinned_suite.sh <label>"; exit 2; }
command -v uv >/dev/null || PATH="$HOME/.local/bin:$PATH"
# shellcheck source=scripts/lib/bound.sh
. scripts/lib/bound.sh
TO=$(resolve_bound) || { echo "NOT RUN $label $(bound_missing_message)"; exit 1; }
for tool in git uv docker python3; do
  command -v "$tool" >/dev/null || { echo "NOT RUN $label $tool not found"; exit 1; }
done

plan=$(python3 -I scripts/exit_checks.py local-plan "$label") || { echo "NOT RUN $label no plan for this line"; exit 1; }
repo=$(sed -n 1p <<<"$plan"); commit=$(sed -n 2p <<<"$plan"); mode=$(sed -n 3p <<<"$plan")
mapfile -t tests < <(sed -n '4,$p' <<<"$plan")

work=$(mktemp -d "${TMPDIR:-/tmp}/oaf-exit2-suite.XXXXXX") || { echo "NOT RUN $label mktemp"; exit 1; }
# Names of this run's own, with a random suffix, and removed only once this run has made them: a
# container or image of the same name that this run did not create is never touched.
suffix="$$-$(python3 -I -c 'import secrets; print(secrets.token_hex(4))')"
pg="oaf-smoke-exit2pg-$suffix"
git_image="oaf-probe-git:exit2-$suffix"
made_pg=0
made_image=0
cleanup() {
  [ "$made_pg" = 1 ] && { docker rm -f "$pg" >/dev/null 2>&1 || true; }
  [ "$made_image" = 1 ] && { docker image rm "$git_image" >/dev/null 2>&1 || true; }
  chmod -R u+w "$work" 2>/dev/null; rm -rf "$work"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

log="$work/pytest.log"
note() { echo "pinned_suite[$label]: $*"; }
# Every line printed from a log goes through the redactor: db_setup's and pytest's output can carry
# a connection string with its password, or a password= / PGPASSWORD= value.
redact() { python3 -I "$ROOT/scripts/exit_checks.py" redact; }
result() { python3 -I scripts/exit_checks.py local-result "$label" "$1" "$log"; exit $?; }

note "$repo at ${commit:0:7} ($mode): ${tests[*]}"
"$TO" 300 git clone -q --no-checkout "git@github.com:OpenAgenticFramework/$repo.git" "$work/src" \
  && git -C "$work/src" -c advice.detachedHead=false checkout -q "$commit" \
  || { echo "NOT RUN $label could not check out $repo at $commit"; exit 1; }
cd "$work/src" || exit 1
"$TO" 600 uv sync --frozen -q || { echo "NOT RUN $label uv sync --frozen failed in $repo ${commit:0:7}"; exit 1; }

env_args=()
if [ "$mode" = db ]; then
  image=$(sed -n 's/^image=//p' ci/oaf-api-image); want=$(sed -n 's/^commit=//p' ci/oaf-api-image)
  [ -n "$image" ] && [ -n "$want" ] || { echo "NOT RUN $label $repo ${commit:0:7}'s ci/oaf-api-image names no image"; exit 1; }
  docker image inspect "$image" >/dev/null 2>&1 || "$TO" 600 docker pull -q "$image" >/dev/null \
    || { echo "NOT RUN $label could not pull $image (ghcr.io read access)"; exit 1; }
  built=$(docker image inspect "$image" --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}')
  [ "$built" = "$want" ] || { echo "FAIL $label the oaf-api image was built from '$built', not $want"; exit 1; }
  docker run -d --name "$pg" --label "oaf.exit2=$$" -e POSTGRES_PASSWORD=postgres \
    --tmpfs /var/lib/postgresql/data:rw -p 127.0.0.1::5432 "${OAF_EXIT_PG_IMAGE:-postgres:16}" >/dev/null \
    || { echo "NOT RUN $label could not start Postgres"; exit 1; }
  made_pg=1
  port=$(docker port "$pg" 5432/tcp | head -1 | sed 's/.*://')
  ready=""
  for _ in $(seq 1 60); do
    if docker exec "$pg" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; then ready=1; break; fi
    sleep 1
  done
  [ -n "$ready" ] && [ -n "$port" ] || { echo "NOT RUN $label Postgres did not become ready"; exit 1; }
  "$TO" 900 scripts/db_setup.sh "$image" 127.0.0.1 "$port" "$work/secrets" > "$work/setup.log" 2>&1 \
    || { tail -20 "$work/setup.log" | redact; echo "NOT RUN $label $repo's scripts/db_setup.sh failed"; exit 1; }
  env_args=(OAF_TEST_DATABASE_URL="postgresql://postgres:postgres@127.0.0.1:$port/oaf"
            OAF_TEST_SECRETS_DIR="$work/secrets")
  marker=()
else
  printf 'FROM alpine:3.20\nRUN apk add --no-cache git\n' | "$TO" 600 docker build -q -t "$git_image" - >/dev/null \
    || { echo "NOT RUN $label could not build the git box image"; exit 1; }
  made_image=1
  env_args=(OAF_TEST_GIT_IMAGE="$git_image")
  marker=(-m docker)
fi

"$TO" 2400 env "${env_args[@]}" uv run --no-sync pytest "${tests[@]}" "${marker[@]}" -v -rA -p no:cacheprovider \
  > "$log" 2>&1
rc=$?
grep -E '(PASSED|FAILED|ERROR|SKIPPED)' "$log" | grep -E '::test_' | head -40 | redact
tail -3 "$log" | redact
cd "$ROOT" || exit 1
result "$rc"
