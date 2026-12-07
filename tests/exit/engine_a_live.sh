#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# Phase 3 exit check 4, E4 (glue#79, plan Task 15): an engine A agent edits a file in its box and
# returns it as an artifact. Runs oaf-engines' `test_engine_a_edits_file_and_saves_artifact` at the
# commit release.yaml pins for `engines-engine-a`, with the coding CLI copied out of that piece's
# pinned image, and prints one line:
#
#   EXIT-LINE engine_a_edits_file_and_saves_artifact: PASS | FAIL -- <why> | NOT RUN -- <why>
#
#   tests/exit/engine_a_live.sh
#
# The test runs the engine in process with the real CLI and a real provider: a one-route broker
# process holds the key, the engine and the CLI get only a broker token, and mid-run the test scans
# the box's processes and files for the key (oaf-engines tests/engine_a/test_live.py). It needs the
# tenant test key, OAF_LIVE_KEY (never an argument, never printed), and OAF_LIVE_MODEL; the provider
# is OAF_LIVE_PROVIDER, default openrouter like every other live gate here. Without the key the line
# is NOT RUN. On demand only, never in CI. A run costs well under a cent on the low-cost test model.
#
# Needs git with SSH access to the organization, uv, docker with ghcr.io read access, python3.
# Everything it makes (a temporary directory, a stopped container) is removed on every exit path.
set -u
set -o pipefail
cd "$(dirname "$0")/../.."
ROOT=$PWD
LINE=engine_a_edits_file_and_saves_artifact
TEST=tests/engine_a/test_live.py::test_engine_a_edits_file_and_saves_artifact

out() { echo "EXIT-LINE $LINE: $*"; }
command -v uv >/dev/null || PATH="$HOME/.local/bin:$PATH"
# shellcheck source=scripts/lib/bound.sh
. scripts/lib/bound.sh
TO=$(resolve_bound) || { out "NOT RUN -- $(bound_missing_message)"; exit 1; }
for tool in git uv docker python3; do
  command -v "$tool" >/dev/null || { out "NOT RUN -- $tool not found"; exit 1; }
done
[ -n "${OAF_LIVE_KEY:-}" ] || { out "NOT RUN -- no OAF_LIVE_KEY (the tenant test key)"; exit 1; }
[ -n "${OAF_LIVE_MODEL:-}" ] || { out "NOT RUN -- no OAF_LIVE_MODEL"; exit 1; }
case "${OAF_LIVE_PROVIDER:-openrouter}" in
  openrouter) upstream=https://openrouter.ai/api ;;
  anthropic) upstream=https://api.anthropic.com ;;
  *) out "NOT RUN -- OAF_LIVE_PROVIDER ${OAF_LIVE_PROVIDER} has no Anthropic-protocol route"; exit 1 ;;
esac

# The piece's commit and image, from release.yaml's own block for it.
pin=$(python3 -I - release.yaml <<'EOF'
import re, sys
text = open(sys.argv[1]).read()
block = re.search(r"^  engines-engine-a:\n((?:    .*\n|\s*\n)+)", text, re.M)
if not block:
    sys.exit(1)
fields = dict(re.findall(r"^    (commit|image): (\S+)$", block.group(1), re.M))
if set(fields) != {"commit", "image"}:
    sys.exit(1)
print(fields["commit"])
print(fields["image"])
EOF
) || { out "NOT RUN -- release.yaml has no engines-engine-a commit and image"; exit 1; }
commit=$(sed -n 1p <<<"$pin"); image=$(sed -n 2p <<<"$pin")

work=$(mktemp -d "${TMPDIR:-/tmp}/oaf-exit3-e4.XXXXXX") || { out "NOT RUN -- mktemp"; exit 1; }
container=""
relay=""
cleanup() {
  [ -n "$relay" ] && kill "$relay" 2>/dev/null
  [ -n "$container" ] && docker rm -f "$container" >/dev/null 2>&1
  chmod -R u+w "$work" 2>/dev/null; rm -rf "$work"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
note() { echo "engine_a_live: $*"; }

note "oaf-engines at ${commit:0:7}, CLI from $image"
"$TO" 300 git clone -q --no-checkout git@github.com:OpenAgenticFramework/oaf-engines.git "$work/src" \
  && git -C "$work/src" -c advice.detachedHead=false checkout -q "$commit" \
  || { out "NOT RUN -- could not check out oaf-engines at $commit"; exit 1; }
cd "$work/src" || exit 1
"$TO" 600 uv sync --frozen -q || { out "NOT RUN -- uv sync --frozen failed in oaf-engines ${commit:0:7}"; exit 1; }

# The CLI the pinned image runs, and the version the adapter at this commit names.
docker image inspect "$image" >/dev/null 2>&1 || "$TO" 600 docker pull -q "$image" >/dev/null \
  || { out "NOT RUN -- could not pull $image (ghcr.io read access)"; exit 1; }
container=$(docker create "$image") || { out "NOT RUN -- could not create a container of $image"; exit 1; }
# The program name and version come from the adapter at this commit, never from this script.
names=$(uv run --no-sync python -c \
  'from oaf_engines.engine_a.cli import CLI_COMMAND, CLI_VERSION; print(CLI_COMMAND); print(CLI_VERSION)') \
  || { out "NOT RUN -- oaf-engines ${commit:0:7} names no CLI_COMMAND and CLI_VERSION"; exit 1; }
cli=$(sed -n 1p <<<"$names"); want=$(sed -n 2p <<<"$names")
mkdir -p "$work/bin"
docker cp -q "$container:/usr/local/bin/$cli" "$work/bin/$cli" \
  || { out "NOT RUN -- the image has no /usr/local/bin/$cli"; exit 1; }
got=$("$work/bin/$cli" --version | cut -d' ' -f1)
[ -n "$want" ] && [ "$got" = "$want" ] \
  || { out "FAIL -- the image's CLI is '$got', the adapter at ${commit:0:7} names '$want'"; exit 1; }
note "CLI $got"

# live_broker.py before oaf-engines#158 sends to the upstream's host only and drops its path, so an
# upstream whose route sits under a prefix (OpenRouter's /api) needs that prefix put back. The relay
# holds no key: it forwards the broker's request, headers as sent, to the upstream with its path.
if [ "$upstream" != "${upstream#https://*/}" ] && ! grep -q 'upstream.path' tests/engine_a/live_broker.py; then
  python3 -I "$ROOT/tests/exit/upstream_prefix.py" "$upstream" > "$work/relay.port" 2>/dev/null &
  relay=$!
  for _ in $(seq 1 50); do [ -s "$work/relay.port" ] && break; sleep 0.1; done
  port=$(head -1 "$work/relay.port")
  [ -n "$port" ] || { out "NOT RUN -- the upstream relay did not start"; exit 1; }
  upstream="http://127.0.0.1:$port"
fi

log="$work/pytest.log"
"$TO" 1200 env OAF_LIVE_UPSTREAM="$upstream" PATH="$work/bin:$PATH" \
  uv run --no-sync pytest "$TEST" -v -s -rA -p no:cacheprovider > "$log" 2>&1
rc=$?
# The test prints the run, the artifact's digest and the scan; it prints nothing secret.
grep -E '^tests/engine_a/test_live.py::|artifact sha256|passed|failed|error' "$log" | head -10
if [ "$rc" = 0 ] && grep -q "1 passed" "$log"; then
  out PASS
  exit 0
fi
why=$(grep -E '^E ' "$log" | head -1 | cut -c1-240)
out "FAIL -- pytest exit $rc${why:+: $why}"
exit 1
