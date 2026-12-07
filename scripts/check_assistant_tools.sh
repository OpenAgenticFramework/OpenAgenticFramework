#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# The assistant tools gate (3 Dec 2026): scripts/check_assistant_tools.py on release.yaml, then the
# 3 Dec pair planted on a copy. Run by the Smoke job, before the stack comes up.
#
#   scripts/check_assistant_tools.sh <oaf-kernel checkout>     (full history; ghcr.io read access)
#
# The box manifest is read from the pinned engines-minimal image, which installs oaf-box at the
# `box` commit (its distribution's direct_url.json names the commit, and the checker refuses a
# commit other than release.yaml's). The image is pulled here; the smoke after this pulls it anyway.
#
# Two runs of the checker:
#
#   1. release.yaml as committed: it must exit 0 with all five lines PASS (rules 1, 2, 4 and 5
#      for the orchestrator, rule 3 for the api);
#   2. the PLANTED control: a commit made here, in the kernel checkout only (never pushed), whose
#      m15_assistant.py is the orchestrator's pinned one with the single `"recipes.find"` entry
#      of ASSISTANT_TOOLS removed -- the shape of the 3 Dec pair (glue#751: an orchestrator kernel
#      that did not list recipes.find, beside a box that served it). A copy of release.yaml names
#      that commit as the orchestrator's kernel. It must exit 1 with `FAIL rule 1 orchestrator`
#      naming 'recipes.find'. The planted file and the copy are each checked to differ first, so
#      an edit that matched nothing cannot pass as a control. It needs a box that carries
#      recipes.find (0.6.0 on): if the pinned box ever drops it, this control fails and says why.
#      The public oaf-kernel starts at one commit, so no real older commit without recipes.find
#      exists to name; the defect is planted instead.
#
# Every check prints PASS or FAIL <why>; a step that could not run fails the gate.
set -u
cd "$(dirname "$0")/.."

KERNEL=${1:-}
T=600
rc=0
fail() { echo "FAIL $*"; rc=1; }
died() { echo "FAIL the assistant tools gate did not run: $*"; exit 1; }

[ -n "$KERNEL" ] || died "usage: scripts/check_assistant_tools.sh <oaf-kernel checkout>"
command -v python3 >/dev/null || died "python3 not found"
command -v docker >/dev/null || died "docker not found"
# shellcheck source=scripts/lib/bound.sh
. "$(dirname "$0")/lib/bound.sh"
TO=$(resolve_bound) || died "$(bound_missing_message)"

TMP=$(mktemp -d) || died "could not make a temporary directory"
trap 'rm -rf "$TMP"' EXIT

engine=$(python3 -I -c 'import sys; sys.path.insert(0, "scripts"); from gen_compose import parse_manifest; print(parse_manifest(open("release.yaml").read())["pieces"]["engines-minimal"]["image"])') \
  || died "release.yaml names no engines-minimal image"
"$TO" "$T" docker pull -q "$engine" >/dev/null || died "pulling the engines image $engine"
"$TO" "$T" docker run --rm --network none --read-only --cap-drop ALL --entrypoint python "$engine" -I -c '
import importlib.metadata as md, importlib.resources as r, json
url = json.loads(md.distribution("oaf-box").read_text("direct_url.json"))
manifest = json.loads((r.files("oaf_box.assistant_tools") / "oaf-extension.json").read_text())
print(json.dumps({"commit": url["vcs_info"]["commit_id"], "manifest": manifest}))
' > "$TMP/box.json" || died "reading oaf/assistant's manifest from $engine"

checker() {  # checker <release.yaml>; prints its lines, returns its status
  "$TO" "$T" python3 -I scripts/check_assistant_tools.py "$1" "$KERNEL" --box-manifest "$TMP/box.json" 2>&1
}

# 1. The committed release: exit 0 and exactly five PASS lines, so a checker that dropped a reader
#    or a rule cannot pass on its exit status alone.
out=$(checker release.yaml); status=$?
printf '%s\n' "$out" | sed 's/^/  /'
passed=$(printf '%s\n' "$out" | grep -cE '^PASS rule [1-5] ')
if [ "$status" -eq 0 ] && [ "$passed" -eq 5 ]; then
  echo "PASS release.yaml: every reader's kernel knows every tool the api serves with the pinned box"
else
  fail "release.yaml: exit $status, $passed of 5 lines PASS"
fi

# 2. The 3 Dec pair, planted: a local kernel commit without recipes.find, named on a copy.
M15=src/oaf_kernel/contracts/m15_assistant.py
orch_kernel=$(sed -n '/^  orchestrator:$/,/^  [a-z]/ s/^    kernel: [0-9.]*+\([0-9a-f]*\).*/\1/p' release.yaml | head -1)
planted=""
if [ -n "$orch_kernel" ] && src=$(git -C "$KERNEL" show "$orch_kernel:$M15" 2>/dev/null); then
  edited=$(printf '%s\n' "$src" | sed '/^    "recipes\.find": "[A-Za-z]*",$/d')
  if [ "$edited" != "$src" ]; then
    blob=$(printf '%s\n' "$edited" | git -C "$KERNEL" hash-object -w --stdin)
    idx="$TMP/control.index"
    tree=$(GIT_INDEX_FILE="$idx" sh -c 'git -C "$1" read-tree "$2" && git -C "$1" update-index --cacheinfo "100644,$3,$4" && git -C "$1" write-tree' _ "$KERNEL" "$orch_kernel" "$blob" "$M15")
    planted=$(git -C "$KERNEL" -c user.name=control -c user.email=control@invalid \
      commit-tree "$tree" -p "$orch_kernel" -m "control: ASSISTANT_TOOLS without recipes.find")
  fi
fi
if [ -z "$planted" ]; then
  fail "control: could not plant: no orchestrator kernel commit, or its ASSISTANT_TOOLS has no recipes.find entry"
else
  short=${planted:0:7}
  sed "/^  orchestrator:$/,/^  [a-z]/ s/^    kernel: .*/    kernel: 0.8.0+$planted/" \
    release.yaml > "$TMP/release-3dec.yaml"
  if cmp -s release.yaml "$TMP/release-3dec.yaml"; then
    fail "control: could not plant: the orchestrator's kernel line is missing"
  else
    out=$(checker "$TMP/release-3dec.yaml"); status=$?
    printf '%s\n' "$out" | sed 's/^/  /'
    if [ "$status" -eq 1 ] && printf '%s\n' "$out" \
         | grep -E "^FAIL rule 1 orchestrator \(kernel $short\): does not know " | grep -qF "'recipes.find'"; then
      echo "PASS control: a planted orchestrator kernel without recipes.find ($short) fails rule 1 on recipes.find"
    else
      fail "control: the planted kernel was not caught: exit $status, no FAIL rule 1 naming recipes.find"
    fi
  fi
fi

exit "$rc"
