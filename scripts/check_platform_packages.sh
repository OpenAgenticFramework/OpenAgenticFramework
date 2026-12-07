#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# The platform packages gate (OpenAgenticFramework#731): scripts/check_platform_packages.py on
# release.yaml, then one planted control per rule, live, through the same docker reads. Run by the
# release gate (scripts/release_gate.sh). Heavy: pulls the pinned api and engines images and builds
# five local images on top of the pinned api image; the runner host/the build host or the self-hosted runner only.
#
#   scripts/check_platform_packages.sh          (needs ghcr.io read access for the pinned images)
#
# Seven runs of the checker. Every control image is the pinned api image with its packages
# directory replaced, so the installer's verifier the check runs is the release's own:
#
#   1. release.yaml as committed, which must pass and name all three rules;
#   2. the POSITIVE control: an image carrying oaf/builtin and oaf/assistant signed by the pinned
#      engines image's own oaf-box build, under a root made for this run, with release.yaml's
#      fingerprint set to that root. It must pass all three rules. On today's main the real run
#      compares no package at all (the pinned api image carries none), so this is the only live
#      evidence that the image read, the producer and the certificate read work;
#   3. rule 1's control: the same fingerprint against an image carrying an empty packages directory
#      (oaf-api#556's empty build). It must fail rule 1 and only rule 1;
#   4. rule 2's control: oaf/assistant built from the same oaf-box with one module changed (one
#      line appended), signed by the same root, beside the real oaf/builtin -- packages signed from
#      code that is not the box pin's. It must fail rule 2 and only rule 2;
#   5. rule 3's control: the positive image with release.yaml naming another root. It must fail
#      rule 3 and only rule 3;
#   6. rule 3's verification control: the positive packages with ONE BYTE of oaf/assistant's
#      signature flipped (the envelope still parses, its payload and key ids still line up), so
#      only the installer's verifier can see it. It must fail rule 3 and only rule 3;
#   7. the extractor's limit: oaf/builtin with one entry more than the kernel's
#      DEFAULT_LIMITS.max_members (read from the pinned api image), validly signed. It must fail as
#      a refused mount ("the installer's extractor refuses it") with all three rules passing.
#
# The 2 Dec 2026 disagreement itself (oaf/assistant from 8e07132 against box e3fe59b, by digest) is
# a control of tests/test_check_platform_packages.py, on the real packages oaf-box built at
# 8e07132; it is not repeated here because it needs two engines images from old pins.
#
# **The root.** Made inside one container of the pinned engines image (as scripts/first_run.sh
# makes its per-run root), used there to sign, and gone when that container exits: never a file,
# an argument, an output or a log line. Only its public fingerprint leaves. It is no release root.
#
# Every check prints PASS or FAIL <why>; a step that could not run fails the gate.
set -u
cd "$(dirname "$0")/.."

T=900                    # seconds for any one docker step or checker run
rc=0
fail() { echo "FAIL $*"; rc=1; }
died() { echo "FAIL the platform packages gate did not run: $*"; exit 1; }

TMP=$(mktemp -d) || died "could not make a temporary directory"
TAG="oaf-probe-731-$$"
cleanup() {
  docker image rm -f "$TAG-good" "$TAG-empty" "$TAG-other" "$TAG-flipped" "$TAG-big" \
    >/dev/null 2>&1 || true
  rm -rf "$TMP"
}
trap cleanup EXIT

command -v python3 >/dev/null || died "python3 not found"
command -v docker >/dev/null || died "docker not found"
# shellcheck source=scripts/lib/bound.sh
. "$(dirname "$0")/lib/bound.sh"
TO=$(resolve_bound) || died "$(bound_missing_message)"
echo "bounded by: $TO"

checker() {  # checker <release.yaml> [--api-image <ref>]; prints its lines, returns its status
  "$TO" "$T" python3 -I scripts/check_platform_packages.py "$@" 2>&1
}

# A run passes when it exits 0 AND names three rules, each PASS: a checker that dropped a rule
# would otherwise pass this gate on its exit status alone.
expect_pass() {  # expect_pass <label> <args...>
  local label=$1 out status named; shift
  out=$(checker "$@"); status=$?
  printf '%s\n' "$out" | sed 's/^/  /'
  named=$(printf '%s\n' "$out" | sed -nE 's/^PASS (rule [123]):.*/\1/p' | sort -u | wc -l)
  if [ "$status" -eq 0 ] && [ "$named" -eq 3 ]; then echo "PASS $label"
  else fail "$label: exit $status, $named of 3 rules passed"; fi
}

# A control passes when the checker exits 1 with rule N FAILED and the other two PASSED: a control
# that fails for some other reason has not exercised the rule it was planted for.
expect_rule() {  # expect_rule <n> <label> <args...>
  local n=$1 label=$2 out status own others stray; shift 2
  out=$(checker "$@"); status=$?
  printf '%s\n' "$out" | sed 's/^/  /'
  own=$(printf '%s\n' "$out" | grep -c "^FAIL rule $n:")
  others=$(printf '%s\n' "$out" | grep -E "^PASS rule [123]:" | grep -vc "^PASS rule $n:")
  # Any other FAIL (a mount that is not self-consistent, say) is a second reason, and a control
  # with two reasons has not shown that its own rule caught the fault.
  stray=$(printf '%s\n' "$out" | grep "^FAIL " | grep -v "^FAIL rule $n:" | grep -vc "^FAIL platform packages:")
  if [ "$status" -eq 1 ] && [ "$own" -eq 1 ] && [ "$others" -eq 2 ] && [ "$stray" -eq 0 ]; then
    echo "PASS control: $label fails rule $n"
  else
    fail "control: $label: exit $status, rule $n failed $own time(s), $others other rule(s) passed, $stray other FAIL line(s)"
  fi
}

# The extractor's control: exit 1, the refusal of a mount by the installer's extractor, all three
# rules passing, and no other FAIL.
expect_refused_mount() {  # expect_refused_mount <label> <args...>
  local label=$1 out status own passed stray; shift
  out=$(checker "$@"); status=$?
  printf '%s\n' "$out" | sed 's/^/  /'
  own=$(printf '%s\n' "$out" | grep -c "^FAIL image package .*: the installer's extractor refuses it")
  passed=$(printf '%s\n' "$out" | grep -cE "^PASS rule [123]:")
  stray=$(printf '%s\n' "$out" | grep "^FAIL " | grep -v "the installer's extractor refuses it" \
          | grep -vc "^FAIL platform packages:")
  if [ "$status" -eq 1 ] && [ "$own" -eq 1 ] && [ "$passed" -eq 3 ] && [ "$stray" -eq 0 ]; then
    echo "PASS control: $label is refused by the installer's extractor"
  else
    fail "control: $label: exit $status, $own extractor refusal(s), $passed rule(s) passed, $stray other FAIL line(s)"
  fi
}

# 1. The committed release.
expect_pass "release.yaml: the image's packages, the box pin and the root agree" release.yaml

# The controls need the pinned engines image (the signer and the producer) and the pinned api
# image (the base of every control image, and the verifier).
api=$(python3 -I -c 'import sys; sys.path.insert(0, "scripts"); from gen_compose import parse_manifest; print(parse_manifest(open("release.yaml").read())["pieces"]["api"]["image"])') \
  || died "release.yaml names no api image"
engine=$(python3 -I -c 'import sys; sys.path.insert(0, "scripts"); from gen_compose import parse_manifest; print(parse_manifest(open("release.yaml").read())["pieces"]["engines-minimal"]["image"])') \
  || died "release.yaml names no engines-minimal image"
"$TO" "$T" docker pull -q "$engine" >/dev/null || died "pulling the engines image $engine"
"$TO" "$T" docker pull -q "$api" >/dev/null || died "pulling the api image $api"
# The entry limit the installer applies, from the kernel the pinned api image carries.
max_members=$("$TO" "$T" docker run --rm --network none --read-only --cap-drop ALL \
  --entrypoint python "$api" -I -c 'from oaf_kernel.packages.extract import DEFAULT_LIMITS; print(DEFAULT_LIMITS.max_members)') \
  || died "reading the extractor's entry limit from the api image"
printf '%s' "$max_members" | grep -qxE '[0-9]+' || died "the api image's entry limit is not a number: $max_members"
# An oaf/builtin with one entry more than that limit, signed like any other (run in the signer).
cat > "$TMP/big.py" <<'PY'
import json, os, tempfile
from pathlib import Path
from oaf_box.builtin.build import build_tree, load_root_key, pack, sign
from oaf_kernel.packages import identity_digest
root = load_root_key(os.environ["OAF_PLATFORM_ROOT_KEY"].encode())
with tempfile.TemporaryDirectory() as work:
    tree = build_tree(Path(work) / "tree", arch="x86_64")
    pad = tree / "pad"
    pad.mkdir()
    for i in range(int(os.environ["OAF_MAX_MEMBERS"]) + 1):
        (pad / str(i)).write_bytes(b"")
    identity = identity_digest(tree)
    data = json.loads((tree / "oaf-extension.json").read_bytes())
    mount = Path("/out/big/b") / identity.removeprefix("sha256:")
    mount.mkdir(parents=True)
    pack(tree, mount / "package.oafx")
signed = sign(identity, data, root)
(mount / f"{signed.key_id}.sig").write_bytes(signed.signature)
(mount / f"{signed.key_id}.cert").write_bytes(signed.certificate)
PY

# Sign: the real oaf/builtin and oaf/assistant, and a second oaf/assistant from a copy of the
# installed oaf-box with one line appended to one module. One root, made and used in here only.
mkdir -p "$TMP/good" "$TMP/other" "$TMP/empty" "$TMP/big" || died "mkdir"
fp=$("$TO" "$T" docker run --rm --network none --read-only --cap-drop ALL \
      --security-opt no-new-privileges:true --user "$(id -u):$(id -g)" \
      --tmpfs /tmp:rw,nosuid,nodev,size=256m -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1 \
      -e OAF_MAX_MEMBERS="$max_members" \
      -v "$TMP:/out" --entrypoint sh "$engine" -c '
set -eu
OAF_PLATFORM_ROOT_KEY=$(python -c "
from cryptography.hazmat.primitives import serialization as s
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
k = Ed25519PrivateKey.generate()
print(k.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()).decode(), end=str())
")
export OAF_PLATFORM_ROOT_KEY
fp=$(python -m oaf_box.builtin.build fingerprint)
python -m oaf_box.builtin.build release --out /out/good/b --arch x86_64 --root-fingerprint "$fp" >/dev/null
python -m oaf_box.builtin.build release --package assistant --out /out/good/a --arch x86_64 \
  --root-fingerprint "$fp" >/dev/null
src=$(python -c "import oaf_box, os; print(os.path.dirname(oaf_box.__file__))")
mkdir /tmp/alt && cp -R "$src" /tmp/alt/oaf_box
printf "\n# planted: not the pinned box code\n" >> /tmp/alt/oaf_box/assistant_tools/runs.py
# Through the library, not `build release`: since oaf-box#127 the command refuses a package whose
# content released.json does not record at its version (exit 4), which is exactly what this
# planted copy is. write_mount signs what it is given, at the manifest version, with the same root.
PYTHONPATH=/tmp/alt python -c "
import os
from pathlib import Path
from oaf_box.builtin.build import SPECS, load_root_key, write_mount
root = load_root_key(os.environ[\"OAF_PLATFORM_ROOT_KEY\"].encode())
write_mount(Path(\"/out/other/a\"), root, arch=\"x86_64\", spec=SPECS[\"assistant\"])
" >/dev/null
python -I /out/big.py
unset OAF_PLATFORM_ROOT_KEY
echo "$fp"
') || died "signing the control packages in the engines image (its errors are above)"
printf '%s' "$fp" | grep -qxE 'sha256:[0-9a-f]{64}' || died "the control root's fingerprint is not sha256:<64 hex>"
cp -R "$TMP/good/b" "$TMP/other/b" || died "copying oaf/builtin into the rule 2 control"
cp -R "$TMP/good/a" "$TMP/big/a" || died "copying oaf/assistant into the extractor control"
# One byte of oaf/assistant's signature flipped, the envelope kept valid JSON and base64 and its
# payload and key id untouched: only a real signature verification can tell.
mkdir -p "$TMP/flipped" && cp -R "$TMP/good/a" "$TMP/good/b" "$TMP/flipped/" || died "copying the flipped control"
sig=$(ls "$TMP"/flipped/a/*/*.sig) || died "no oaf/assistant signature to flip"
python3 -I - "$sig" <<'PY' || died "flipping a byte of the signature"
import base64, json, sys
path = sys.argv[1]
env = json.load(open(path))
raw = bytearray(base64.b64decode(env["signatures"][0]["sig"]))
raw[0] ^= 1
env["signatures"][0]["sig"] = base64.b64encode(bytes(raw)).decode()
open(path, "w").write(json.dumps(env, separators=(",", ":"), sort_keys=True))
PY
cmp -s "$sig" "$TMP/good/a/$(basename "$(dirname "$sig")")/$(basename "$sig")" && died "the flipped signature is unchanged"
[ "$(ls "$TMP"/big/b/*/package.oafx 2>/dev/null | wc -l)" -eq 1 ] || died "the signer wrote no over-limit oaf/builtin"
good_a=$(ls "$TMP/good/a"); other_a=$(ls "$TMP/other/a")
[ -n "$good_a" ] && [ -n "$other_a" ] && [ "$good_a" != "$other_a" ] \
  || died "the changed oaf/assistant has the same identity as the real one, so the rule 2 control plants nothing"
echo "control root: $fp; oaf/assistant real ${good_a:0:12}, changed ${other_a:0:12}"

# Each control image is the pinned api image with its packages directory emptied and refilled, so
# the verifier the check runs in it is the release's own installer code.
build() {  # build <name> <dir>
  mkdir -p "$TMP/ctx-$1/pkgs" && cp -R "$2/." "$TMP/ctx-$1/pkgs/" && : > "$TMP/ctx-$1/pkgs/.gitkeep" \
    && printf 'FROM %s\nUSER root\nRUN rm -rf /usr/share/oaf/platform-packages && mkdir /usr/share/oaf/platform-packages\nCOPY pkgs/ /usr/share/oaf/platform-packages/\nUSER oaf\n' "$api" > "$TMP/ctx-$1/Dockerfile" \
    && "$TO" "$T" docker build -q -t "$TAG-$1" "$TMP/ctx-$1" >/dev/null
}
build good "$TMP/good" || died "building the positive control image"
build empty "$TMP/empty" || died "building the empty control image"
build other "$TMP/other" || died "building the rule 2 control image"
build flipped "$TMP/flipped" || died "building the flipped-signature control image"
build big "$TMP/big" || died "building the over-limit control image"
# The over-limit archive must be refused for its entry count and nothing else: with only
# max_members raised, the same extractor in the same image accepts it.
"$TO" "$T" docker run --rm --network none --read-only --cap-drop ALL --tmpfs /tmp:rw,size=256m \
  --entrypoint python "$TAG-big" -I -c '
import dataclasses, pathlib, tempfile
from oaf_kernel.packages import safe_extract
from oaf_kernel.packages.extract import DEFAULT_LIMITS
(archive,) = [p for p in pathlib.Path("/usr/share/oaf/platform-packages/b").rglob("package.oafx")]
with tempfile.TemporaryDirectory() as t:
    safe_extract(archive, pathlib.Path(t) / "x",
                 limits=dataclasses.replace(DEFAULT_LIMITS, max_members=DEFAULT_LIMITS.max_members * 2))
' || died "the over-limit oaf/builtin is refused even with the entry limit raised, so the control would not be testing the limit"

# release.yaml with only the fingerprint changed.
with_root() {  # with_root <fingerprint> <out>
  sed -E "s/^platform_root_fingerprint: .*/platform_root_fingerprint: $1/" release.yaml > "$2"
  grep -qx "platform_root_fingerprint: $1" "$2"
}
with_root "$fp" "$TMP/release-root.yaml" || died "writing the control release"
with_root "sha256:$(printf '1%.0s' $(seq 64))" "$TMP/release-other-root.yaml" || died "writing the control release"

# 2. The positive control.
expect_pass "control: packages signed from the pinned box under the pinned root" \
  "$TMP/release-root.yaml" --api-image "$TAG-good"
# 3. Rule 1.
expect_rule 1 "a fingerprint set against an image with no packages" \
  "$TMP/release-root.yaml" --api-image "$TAG-empty"
# 4. Rule 2.
expect_rule 2 "oaf/assistant signed from code that is not the box pin's" \
  "$TMP/release-root.yaml" --api-image "$TAG-other"
# 5. Rule 3.
expect_rule 3 "a fingerprint that is not the signing root" \
  "$TMP/release-other-root.yaml" --api-image "$TAG-good"
# 6. Rule 3, by verification.
expect_rule 3 "oaf/assistant with one byte of its signature flipped" \
  "$TMP/release-root.yaml" --api-image "$TAG-flipped"
# 7. The extractor's limit.
expect_refused_mount "oaf/builtin with $((max_members + 1)) padding entries" \
  "$TMP/release-root.yaml" --api-image "$TAG-big"

if [ "$rc" -eq 0 ]; then echo "platform packages gate: PASS"; else echo "platform packages gate: FAIL"; fi
exit "$rc"
