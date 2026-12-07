#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# Build every platform image from the public source, and install from those images.
# docs/operations/install.md, "Build everything from source", is the page for people.
#
# What it does, in order:
#   1. clones each component repository from github.com/OpenAgenticFramework over https;
#   2. starts a throwaway registry (registry:2) on 127.0.0.1:5000, so every image gets a real digest;
#   3. builds the images with `docker buildx build` (no SSH key, no registry login) and pushes each
#      one to that registry as localhost:5000/<image>;
#   4. makes a signing root of this host's own, signs the platform packages oaf/builtin and
#      oaf/assistant with it, and builds them into the api and workflow box images;
#   5. writes a release file naming those digests and that root (scripts/source_release.py) and
#      generates its compose file with scripts/gen_compose.py;
#   6. with --up, starts the platform from that compose file.
#
# The committed release.yaml and compose.yaml are read, never written. Everything else goes under
# the work directory.
#
# Usage, from the repository root:
#   scripts/build_from_source.sh [--up]
#
# Settings (environment):
#   OAF_SRC_DIR         work directory (default: ./build-from-source)
#   OAF_SRC_REF         git ref to build in every component repository (default: main)
#   OAF_SRC_REF_<REPO>  that ref for one repository, e.g. OAF_SRC_REF_OAF_API=v0.8.3
#                       (the repository name upper-cased, dashes as underscores)
#   OAF_SRC_GIT_BASE    where the repositories are cloned from
#                       (default: https://github.com/OpenAgenticFramework)
#   OAF_SRC_REGISTRY    the registry container's name (default: oaf-src-registry)
#   OAF_SRC_REGISTRY_PORT  its port on 127.0.0.1 (default: 5000)
#   OAF_SRC_NO_CACHE=1  build with --no-cache --pull, so no layer comes from an earlier build on
#                       this host (one made with credentials, for instance)
#   OAF_SRC_ENGINE_A=1  also build Engine A (oaf-engines images/engine-a). It installs a
#                       third-party CLI under that vendor's licence, so it is off by default and
#                       the release written leaves Engine A out.
#   COMPOSE_PROJECT_NAME, OAF_UI_PORT, OAF_API_PORT and every other install setting are read by
#   `docker compose` as on a normal install (install.md, Settings).
#
# Needs: Docker Engine 26+ with Compose 2.26+ and buildx, git, python3 (3.11+), and port 5000 free
# on 127.0.0.1 for the registry. Builds from Docker Hub, ghcr.io (public base images), PyPI, the npm
# registry and github.com; no account on any of them.
set -euo pipefail
cd "$(dirname "$0")/.."
GLUE=$PWD

UP=0
case "${1:-}" in
  --up) UP=1 ;;
  "") ;;
  -h|--help) sed -n '5,40p' "$0"; exit 0 ;;
  *) echo "usage: $0 [--up]" >&2; exit 2 ;;
esac

fail() { echo "build-from-source: FAIL: $*" >&2; exit 1; }
say() { echo "build-from-source: $*"; }

WORK=$(mkdir -p "${OAF_SRC_DIR:-build-from-source}" && cd "${OAF_SRC_DIR:-build-from-source}" && pwd)
GIT_BASE="${OAF_SRC_GIT_BASE:-https://github.com/OpenAgenticFramework}"
REGISTRY_NAME="${OAF_SRC_REGISTRY:-oaf-src-registry}"
# registry:2 by digest, as every image the install runs is pinned.
REGISTRY_IMAGE="registry:2@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373"
# Docker pushes to a registry on localhost over plain http only when its name carries the port.
PORT="${OAF_SRC_REGISTRY_PORT:-5000}"
REG="localhost:$PORT"

command -v git >/dev/null || fail "git not found"
command -v python3 >/dev/null || fail "python3 not found"
docker buildx version >/dev/null 2>&1 \
  || fail "docker buildx not found (DOCKER_CONFIG=${DOCKER_CONFIG:-~/.docker}: is the buildx plugin installed?)"
docker compose version >/dev/null 2>&1 || fail "docker compose not found"

# --- 1. the source ----------------------------------------------------------------------------
REPOS=(oaf-api oaf-ui oaf-runner oaf-orchestrator oaf-triggers oaf-engines oaf-box)
mkdir -p "$WORK/src"
for repo in "${REPOS[@]}"; do
  var="OAF_SRC_REF_$(printf '%s' "$repo" | tr 'a-z-' 'A-Z_')"
  ref="${!var:-${OAF_SRC_REF:-main}}"
  dir="$WORK/src/$repo"
  rm -rf "$dir"
  git init -q "$dir"
  git -C "$dir" fetch -q --depth 1 "$GIT_BASE/$repo.git" "$ref" \
    || fail "fetching $repo at '$ref' from $GIT_BASE"
  git -C "$dir" -c advice.detachedHead=false checkout -q FETCH_HEAD
  say "$repo $(git -C "$dir" rev-parse HEAD) ($ref)"
done
SRC="$WORK/src"

# --- 2. the registry --------------------------------------------------------------------------
if [ -z "$(docker ps -q --filter "name=^${REGISTRY_NAME}$")" ]; then
  docker rm -f "$REGISTRY_NAME" >/dev/null 2>&1 || true
  docker run -d --name "$REGISTRY_NAME" -p "127.0.0.1:$PORT:5000" \
    "$REGISTRY_IMAGE" >/dev/null || fail "starting the local registry on 127.0.0.1:$PORT"
fi
for _ in $(seq 30); do
  curl -fsS -o /dev/null "http://127.0.0.1:$PORT/v2/" 2>/dev/null && break
  sleep 1
done
curl -fsS -o /dev/null "http://127.0.0.1:$PORT/v2/" || fail "the local registry does not answer on 127.0.0.1:$PORT"

# --- 3. the images ----------------------------------------------------------------------------
# build NAME TAG CONTEXT DOCKERFILE [buildx args...]: builds, pushes localhost/NAME:TAG and sets
# DIGEST to `localhost:PORT/NAME@sha256:...`, the digest the registry answered for the push.
mkdir -p "$WORK/logs"
CACHE_ARGS=()
[ "${OAF_SRC_NO_CACHE:-0}" = 1 ] && CACHE_ARGS=(--no-cache --pull)
build() {
  local name=$1 tag=$2 ctx=$3 file=$4; shift 4
  local ref="$REG/$name:$tag" log="$WORK/logs/$name-$tag.log" commit
  commit=$(git -C "$ctx" rev-parse HEAD)
  say "building $ref from $(basename "$ctx") ${commit:0:7} (log: $log)"
  docker buildx build --builder default -f "$ctx/$file" \
    --label "org.opencontainers.image.revision=$commit" \
    --label "org.opencontainers.image.source=$GIT_BASE/$(basename "$ctx")" \
    "${CACHE_ARGS[@]}" -t "$ref" "$@" "$ctx" >"$log" 2>&1 \
    || { tail -40 "$log"; fail "building $ref (the end of its log is above)"; }
  local out
  out=$(docker push "$ref" 2>&1) || { printf '%s\n' "$out" | tail -20; fail "pushing $ref"; }
  local d
  d=$(printf '%s\n' "$out" | sed -nE 's/.*digest: (sha256:[0-9a-f]{64}).*/\1/p' | tail -n 1)
  [ -n "$d" ] || { printf '%s\n' "$out" | tail -20; fail "no digest in the push of $ref"; }
  DIGEST="$REG/$name@$d"
  echo "$DIGEST $commit" >> "$WORK/images.txt"
  say "  $DIGEST"
}
: > "$WORK/images.txt"

build oaf-engines-minimal src "$SRC/oaf-engines" images/minimal/Dockerfile --target minimal
ENGINES_MINIMAL=$DIGEST
build oaf-engines-minimal ingestion "$SRC/oaf-engines" images/minimal/Dockerfile --target ingestion
INGESTION=$DIGEST
ENGINE_A=""
if [ "${OAF_SRC_ENGINE_A:-0}" = 1 ]; then
  build oaf-engines-engine-a src "$SRC/oaf-engines" images/engine-a/Dockerfile
  ENGINE_A=$DIGEST
fi
build oaf-box-diagnostic src "$SRC/oaf-box" images/diagnostic/Dockerfile
DIAGNOSTIC=$DIGEST

# --- 4. this host's platform root, and what it signs ------------------------------------------
# As scripts/first_run.sh's per-run root: one container of the engine image just built (it carries
# oaf-box's build tool) makes an Ed25519 key, signs oaf/builtin and oaf/assistant, verifies both
# and prints only the public fingerprint. The key never leaves that container, so nothing can sign
# for this root again: rebuilding means running this script again, with a new root.
PKG="$WORK/platform-packages"
rm -rf "$PKG" && mkdir -p "$PKG"
FP=$(docker run --rm --network none --read-only --cap-drop ALL \
      --security-opt no-new-privileges:true --user "$(id -u):$(id -g)" \
      --tmpfs /tmp:rw,nosuid,nodev,size=64m -e HOME=/tmp \
      -v "$PKG:/out" --entrypoint sh "$ENGINES_MINIMAL" -c '
set -eu
OAF_PLATFORM_ROOT_KEY=$(python -c "
from cryptography.hazmat.primitives import serialization as s
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
k = Ed25519PrivateKey.generate()
print(k.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()).decode(), end=str())
")
export OAF_PLATFORM_ROOT_KEY
fp=$(python -m oaf_box.builtin.build fingerprint)
python -m oaf_box.builtin.build release --out /out/builtin --arch x86_64 --root-fingerprint "$fp" >/dev/null
python -m oaf_box.builtin.build release --package assistant --out /out/assistant --arch x86_64 \
  --root-fingerprint "$fp" >/dev/null
unset OAF_PLATFORM_ROOT_KEY
python -m oaf_box.builtin.build verify --dir /out/builtin --root-fingerprint "$fp" >/dev/null
python -m oaf_box.builtin.build verify --package assistant --dir /out/assistant --root-fingerprint "$fp" >/dev/null
echo "$fp"
') || fail "signing the platform packages (its errors are above)"
printf '%s' "$FP" | grep -qxE 'sha256:[0-9a-f]{64}' || fail "the signing root's fingerprint is not sha256:<64 hex>"
ls "$PKG"/builtin/*/package.oafx "$PKG"/assistant/*/package.oafx >/dev/null 2>&1 \
  || fail "no signed oaf/builtin or oaf/assistant"
say "platform root $FP (oaf/builtin and oaf/assistant signed with it)"

# The workflow box and the box image carry oaf/builtin and refuse at build time a package that
# does not verify against PLATFORM_ROOT_FINGERPRINT (oaf-box images/*/Dockerfile).
rm -rf "$SRC/oaf-box/source-builtin" && cp -R "$PKG/builtin" "$SRC/oaf-box/source-builtin"
build oaf-workflow src "$SRC/oaf-box" images/workflow/Dockerfile \
  --build-arg BUILTIN_DIR=source-builtin --build-arg PLATFORM_ROOT_FINGERPRINT="$FP"
WORKFLOW=$DIGEST
build oaf-box src "$SRC/oaf-box" images/box/Dockerfile \
  --build-arg BUILTIN_DIR=source-builtin --build-arg PLATFORM_ROOT_FINGERPRINT="$FP"

# The api image carries the platform packages `migrate-api` installs (platform-packages/, which
# the repository ships signed by the maintainers' root). Here they are this host's.
find "$SRC/oaf-api/platform-packages" -mindepth 1 -not -name .gitkeep -delete
cp -R "$PKG/builtin" "$PKG/assistant" "$SRC/oaf-api/platform-packages/"
build oaf-api src "$SRC/oaf-api" Dockerfile --build-arg BUILD_COMMIT="$(git -C "$SRC/oaf-api" rev-parse HEAD)"
API=$DIGEST
for piece in runner orchestrator triggers; do
  build "oaf-$piece" src "$SRC/oaf-$piece" Dockerfile \
    --build-arg BUILD_COMMIT="$(git -C "$SRC/oaf-$piece" rev-parse HEAD)"
  printf -v "IMG_${piece}" '%s' "$DIGEST"
done
build oaf-ui src "$SRC/oaf-ui" Dockerfile
UI=$DIGEST

# --- 5. the release file and its compose file ---------------------------------------------------
OUT="$WORK/oaf-src"
built=(
  "api=$API@$SRC/oaf-api" "ui=$UI@$SRC/oaf-ui" "runner=$IMG_runner@$SRC/oaf-runner"
  "orchestrator=$IMG_orchestrator@$SRC/oaf-orchestrator" "triggers=$IMG_triggers@$SRC/oaf-triggers"
  "engines-minimal=$ENGINES_MINIMAL@$SRC/oaf-engines" "box-ingestion=$INGESTION@$SRC/oaf-engines"
  "box=@$SRC/oaf-box" "box-diagnostic=$DIAGNOSTIC@$SRC/oaf-box" "box-workflow=$WORKFLOW@$SRC/oaf-box"
)
[ -n "$ENGINE_A" ] && built+=("engines-engine-a=$ENGINE_A@$SRC/oaf-engines")
python3 -I scripts/source_release.py --release release.yaml --out "$OUT" --root "$FP" \
  --engines-descriptor "$SRC/oaf-engines/src/oaf_engines/descriptors/engines.json" "${built[@]}" >/dev/null \
  || fail "writing the release file"
python3 -I scripts/gen_compose.py "$OUT/release.yaml" > "$OUT/compose.yaml" \
  || fail "generating the compose file"
say "release file:  $OUT/release.yaml"
say "compose file:  $OUT/compose.yaml"
say "$(wc -l < "$WORK/images.txt") images built and pushed (list: $WORK/images.txt)"

# The generated file names its project `oaf`, as a published install's does. This install gets a
# name of its own (COMPOSE_PROJECT_NAME, default oaf-src) in the .env Compose reads from this
# folder, so it never takes over the containers and volumes of a published install on this host.
touch "$OUT/.env"
grep -q '^COMPOSE_PROJECT_NAME=' "$OUT/.env" \
  || echo "COMPOSE_PROJECT_NAME=${COMPOSE_PROJECT_NAME:-oaf-src}" >> "$OUT/.env"
say "compose project: $(sed -n 's/^COMPOSE_PROJECT_NAME=//p' "$OUT/.env" | tail -n 1)"

# --- 6. the install ---------------------------------------------------------------------------
DC=(docker compose --project-directory "$OUT" -f "$OUT/compose.yaml")
if [ "$UP" = 1 ]; then
  say "starting the platform: ${DC[*]} up -d"
  "${DC[@]}" up -d || fail "docker compose up (docker compose ps -a and its logs say which job failed)"
  "${DC[@]}" ps
fi
say "manage this install with: cd $OUT && docker compose <command>"
