#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# The release gate (ADR 0021 point 5) on the exact pins of release.yaml. Each check prints PASS,
# FAIL <why> or NOT RUN <why>; NOT RUN fails the gate, so a release cannot pass on a check that
# could not run. Heavy: runs compose; the runner host/the build host or the self-hosted runner only.
#
#   scripts/release_gate.sh            (needs ghcr.io read access for the pinned images)
set -u
cd "$(dirname "$0")/.."

results=()
record() { results+=("$1"); echo "$1"; }

# 1. The manifest and the generated file agree, and one kernel major across the pieces.
if out=$(scripts/check_compose_drift.sh 2>&1); then record "PASS compose-drift"
else echo "$out" | tail -20; record "FAIL compose-drift"; fi
if out=$(python3 -I scripts/check_kernel_major.py release.yaml 2>&1); then record "PASS kernel-major"
else echo "$out"; record "FAIL kernel-major"; fi
# The kernel each pinned image installs, read from the image, against the one declared for it and
# kernel_floor. The two checks above read only what release.yaml declares.
if out=$(python3 -I scripts/check_image_kernels.py release.yaml 2>&1); then echo "$out"; record "PASS image-kernels"
else echo "$out"; record "FAIL image-kernels"; fi
# The signed platform packages the api image carries, the box pin and the platform root agree
# (OpenAgenticFramework#731): the committed release, then a live planted control per rule, each of
# which must fail its own rule. One line is recorded for all five runs; their lines are in the log.
if out=$(scripts/check_platform_packages.sh 2>&1); then
  echo "$out"; record "PASS platform-packages"
else
  echo "$out"; record "FAIL platform-packages (the lines above say which rule or control)"
fi

# 2. Compose up on the exact digests: the smoke run, which also checks the second up.
api_image=$(python3 -I scripts/gen_compose.py --images release.yaml | grep '/oaf-api@') || api_image=""
export OAF_SMOKE_PROJECT="${OAF_SMOKE_PROJECT:-oaf-smoke-gate-$$}"
if [ -n "${OAF_SMOKE_EXTRA_COMPOSE:-}" ]; then
  # An override file could swap the images: the run would not be on the exact pins.
  record "FAIL compose up on the exact pins (OAF_SMOKE_EXTRA_COMPOSE is set)"
elif OAF_SMOKE_FREE_PORTS=1 scripts/smoke.sh; then record "PASS compose up on the exact pins"
else record "FAIL compose up on the exact pins"; fi

# 3 and 4. The restore drill and the upgrade from the previous release (glue#146, plan 6.15) are
# oaf-admin commands (M17 section 2b, built in oaf-api), driven from the pinned api image and never
# reimplemented here. scripts/gate_admin.py runs each on a throwaway stack of its own
# ($OAF_SMOKE_PROJECT-drill, $OAF_SMOKE_PROJECT-upgrade: new names only, torn down on every exit
# path) and prints the line. The commands are read from the image's own `oaf-admin --help`: one the
# pinned api does not ship is NOT RUN, which fails the gate like FAIL.
admin_have=""
if [ -n "$api_image" ] && help=$(docker run --rm --network none --entrypoint oaf-admin "$api_image" --help 2>&1); then
  admin_have=$(printf '%s\n' "$help" | sed -n 's/.*{\([a-z,-]*\)}.*/\1/p' | head -1 | tr ',' ' ')
fi
ships() { case " $admin_have " in *" $1 "*) return 0 ;; esac; return 1; }
lacks() { echo "the pinned api's oaf-admin has [${admin_have:-none}], lacks $1"; }

# gate_admin.py runs in the background and is waited for, so a TERM or INT to this script reaches
# it at once (bash defers a trap until a foreground child exits) and its own teardown runs.
admin_pid=""
admin_log=""
prev_compose=""
prev_release=""
#: Appended to the next recorded line (what the upgrade crossed; see `pins` below).
extra=""
stop_admin() {
  if [ -n "$admin_pid" ]; then kill -TERM "$admin_pid" 2>/dev/null; wait "$admin_pid" 2>/dev/null; fi
  # Its line (FAIL ... interrupted, plus anything its teardown left), then this script's own files.
  if [ -n "$admin_log" ]; then grep -E '^(PASS|FAIL|NOT RUN) ' "$admin_log" | tail -1; rm -f "$admin_log"; fi
  [ -z "$prev_compose" ] || rm -f "$prev_compose"
  [ -z "$prev_release" ] || rm -f "$prev_release"
  echo "release gate: FAIL (interrupted)"
  exit 130
}
trap stop_admin INT TERM
run_admin() {
  local label="$1"; shift
  local log rc line
  log=$(mktemp "${TMPDIR:-/tmp}/oaf-gate-admin.XXXXXX")
  admin_log="$log"
  python3 -I scripts/gate_admin.py "$@" > "$log" 2>&1 &
  admin_pid=$!
  wait "$admin_pid"; rc=$?
  admin_pid=""
  # What gate_admin.py says for the log beside its result (a failed step's own output).
  grep '^gate-admin: ' "$log" || true
  line=$(grep -E '^(PASS|FAIL|NOT RUN) ' "$log" | tail -1)
  if [ -z "$line" ]; then
    tail -5 "$log"
    line="FAIL $label (scripts/gate_admin.py printed no result, exit $rc)"
  elif [ "$rc" -ne 0 ] && [ "${line#PASS}" != "$line" ]; then
    line="FAIL $label (printed PASS but exited $rc)"
  fi
  rm -f "$log"
  admin_log=""
  record "$line${extra:+; $extra}"
}

if [ -z "$api_image" ]; then
  record "NOT RUN restore drill (release.yaml names no api image)"
elif ! ships restore-drill; then
  record "NOT RUN restore drill ($(lacks restore-drill))"
else
  run_admin "restore drill" drill --api-image "$api_image" --compose compose.yaml \
    --project "$OAF_SMOKE_PROJECT-drill"
fi

# The previous release is the newest release tag (v20*, by version) before the commit being gated:
# a release is a tag on main, and that is the upgrade most installs take. It may pin the same
# oaf-api X.Y.Z as this release, told apart by commit, or the very same build, which the line then
# says (OpenAgenticFramework#215). It is never passed over for an older tag: one that cannot be
# read, or that pins a later oaf-api X.Y.Z (a downgrade), is NOT RUN with the reason, and so is a
# checkout with no release tag. OAF_GATE_PREV_REF names another ref instead, under the same two
# checks. Neither path accepts the commit being gated. That release is
# brought up and set up to Home by its own first-run E2E
# (setup finished, as on a real install), this release's bootstrap service runs on it from this
# release's compose.yaml (the operator's first step: upgrade-check refuses until it has run,
# oaf-api#364), this release's upgrade-check dry-runs this release's migrations on a copy of it,
# `oaf-admin upgrade` then starts this release on it and registers the service tokens it adds
# (oaf-api#439), and a header-key webhook fired through /v1/hooks must start a run that succeeds.
# No previous release is NOT RUN.
api_version=$(python3 -I -c 'import sys; sys.path.insert(0, "scripts"); import gen_compose as g; print(g.load("release.yaml")["pieces"]["api"]["version"])' 2>/dev/null) || api_version=""
# The api piece's commit: an untagged build (X.Y.Z+<sha>) is proven by it (gate_admin.upgrade_to).
api_commit=$(python3 -I -c 'import sys; sys.path.insert(0, "scripts"); import gen_compose as g; print(g.load("release.yaml")["pieces"]["api"].get("commit", ""))' 2>/dev/null) || api_commit=""
prev=""
prev_why="release.yaml names no oaf-api version"
if [ -n "${OAF_GATE_PREV_REF:-}" ]; then
  prev="$OAF_GATE_PREV_REF"
  if ! why=$(python3 -I scripts/gate_admin.py check-prev "$prev" "$api_version" 2>&1); then
    prev=""; prev_why="OAF_GATE_PREV_REF: $why"
  fi
elif [ -n "$api_version" ]; then
  # prev-release itself skips the gated commit; the check below holds for both paths.
  if ! prev=$(python3 -I scripts/gate_admin.py prev-release "$api_version" 2>&1); then
    prev_why="$prev"; prev=""
  fi
fi
if [ -n "$prev" ] && [ "$(git rev-parse -q --verify "$prev^{commit}" 2>/dev/null)" = "$(git rev-parse HEAD)" ]; then
  prev_why="$prev is the commit being gated, which is no upgrade"; prev=""
fi
# What that upgrade crosses (OpenAgenticFramework#607, ruling U6-6). The previous release is
# whatever was tagged last, so whether the pair changes the oaf-box build behind `oaf/assistant` or
# an engine image is luck. Without this text "the upgrade passed" reads as "the upgrade across a box
# change passed", and that reading is what let #607 reach the beta tester twice. It is never a line
# of its own: a pair that changes neither has nothing to prove, and a second FAIL for an upgrade
# that already failed says nothing new. `scripts/check_upgrade_pins.py` prints the verdict last.
# When that cannot be determined it returns 1 and the upgrade is NOT RUN, which fails the gate: an
# upgrade that crossed nobody knows what is not a PASS.
# It sets `pins_text` rather than printing: a command substitution would run it in a subshell, and
# the temporary manifest it makes would then be invisible to the trap that removes it.
pins_text=""
pins() {
  local out
  if ! prev_release=$(mktemp "${TMPDIR:-/tmp}/oaf-gate-prev-release.XXXXXX") \
     || ! git show "$prev:release.yaml" > "$prev_release" 2>/dev/null; then
    pins_text="coverage unknown: $prev has no release.yaml"
    return 1
  fi
  if out=$(python3 -I scripts/check_upgrade_pins.py "$prev_release" release.yaml 2>&1); then
    pins_text=$(printf '%s\n' "$out" | tail -1)
    case "$pins_text" in "covers: "?*) return 0 ;; esac
  fi
  printf '%s\n' "$out" | tail -3 >&2
  pins_text="coverage unknown: the pins of $prev and this release could not be compared"
  return 1
}

if [ -z "$api_image" ] || [ -z "$api_version" ]; then
  record "NOT RUN upgrade from the previous release (release.yaml names no api image and version)"
elif ! ships upgrade-check; then
  record "NOT RUN upgrade from the previous release ($(lacks upgrade-check))"
elif [ -z "$prev" ]; then
  record "NOT RUN upgrade from the previous release ($prev_why)"
elif ! prev_compose=$(mktemp "${TMPDIR:-/tmp}/oaf-gate-prev.XXXXXX") \
     || ! git show "$prev:compose.yaml" > "$prev_compose" 2>/dev/null; then
  record "NOT RUN upgrade from the previous release ($prev has no compose.yaml)"
elif ! pins; then
  record "NOT RUN upgrade from the previous release ($pins_text)"
else
  extra="$pins_text"
  run_admin "upgrade from the previous release" upgrade --api-image "$api_image" --to "$api_version" \
    ${api_commit:+--commit "$api_commit"} \
    --prev-compose "$prev_compose" --prev-ref "$prev" --new-compose compose.yaml \
    --project "$OAF_SMOKE_PROJECT-upgrade"
  extra=""
fi
[ -z "$prev_compose" ] || rm -f "$prev_compose"
[ -z "$prev_release" ] || rm -f "$prev_release"
trap - INT TERM

# 5. Phase 4's integration tests on the pinned set (phase 4 Task 10, exit check E1): a fresh install
# of these pins set up in a browser, then tests/integration/test_phase4_workflows.py on this host --
# a published workflow fired by its webhook, waiting for an approval across a restart of the api
# and the orchestrator, approved, inspected node by node. first_run.sh tears its project down.
if OAF_FIRSTRUN_SUITE=phase4 OAF_FIRSTRUN_PROJECT="$OAF_SMOKE_PROJECT-p4" scripts/first_run.sh; then
  record "PASS phase 4 workflow integration tests"
else record "FAIL phase 4 workflow integration tests"; fi

echo "--- release gate"
printf '%s\n' "${results[@]}"
for r in "${results[@]}"; do
  case "$r" in PASS*) ;; *) echo "release gate: FAIL"; exit 1 ;; esac
done
echo "release gate: PASS"
