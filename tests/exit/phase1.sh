#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# The phase 1 exit run (glue#36, plan Task 33), on the exact pins of release.yaml. One command:
#
#   tests/exit/phase1.sh
#
# Every check prints one line, PASS <check> <what>, FAIL <check> <why> or NOT RUN <check> <why>, and
# the run exits non-zero unless every line is PASS. NOT RUN fails like FAIL: a check that could not
# run, or whose feature has not shipped in the pinned release yet, has shown nothing. A PENDING
# check names the ticket it waits on in its NOT RUN line; it never skips quietly.
#
#   line-1..line-5   the install lines, on a fresh throwaway stack: scripts/first_run.sh with
#                    OAF_FIRSTRUN_SUITE=exit_phase1 (e2e/exit_phase1/), torn down afterwards. The
#                    stack's mail goes to the overlay's mail catcher, set by the operator over the API
#   line-N-suite     the oaf-api test each of lines 2, 3 and 5 names, reported PASSED by name in its
#                    CI job's log on the pinned commit (a green job alone is not evidence)
#   line-5           the live buyer_restored check, one of the install lines: a buyer deleted and
#                    restored, and the mail read at the catcher; never PASS on the manifest
#   line-6           the release gate's restore drill and upgrade lines; the upgrade is from the
#                    release.yaml of the newest commit on main pinning an earlier oaf-api
#   A6-1..A6-4       plan amendment A6: main protected, owner actions, kernel tag gate, operator guide
#
# The human reviews (Spanish, design, screen reader) are not automated: they are the checklist in
# the phase 1 exit record, signed there (not published; see OAF_EXIT_RECORDS).
#
# Needs: what scripts/first_run.sh needs (Docker Engine 26+, Compose v2, ghcr.io read access, curl,
# ip), and `gh` authenticated with read access to the organization's repositories. Heavy:
# the runner host/the build host or the self-hosted runner only.
#
# Optional: OAF_EXIT_STACK=0   skip the stack (lines 1-5 then print NOT RUN, so the run still fails):
#                              for checking the forge lines alone
#           OAF_EXIT_PROJECT   compose project for the stack (default oaf-smoke-exit1-<pid>). Must
#                              match oaf-smoke-exit1-<digits> and must not exist yet; anything else
#                              is refused before anything starts, since the stack is torn down
set -u
set -o pipefail
cd "$(dirname "$0")/../.."

results=()
record() { results+=("$1"); echo "$1"; }
# One line from a check that prints its own (scripts/exit_checks.py); a crash with no line is NOT RUN.
run_check() {
  local label="$1"; shift
  local out
  out=$("$@" 2>&1); local rc=$?
  local line
  line=$(printf '%s\n' "$out" | grep -E '^(PASS|FAIL|NOT RUN) ' | tail -1)
  if [ -z "$line" ]; then
    printf '%s\n' "$out" | tail -5
    line="NOT RUN $label (the check printed no result, exit $rc)"
  elif [ "$rc" -ne 0 ] && [ "${line#PASS}" != "$line" ]; then
    line="FAIL $label (printed PASS but exited $rc)"
  fi
  record "$line"
}

command -v python3 >/dev/null || { echo "phase1: python3 not found"; exit 1; }
# shellcheck source=scripts/lib/bound.sh
. scripts/lib/bound.sh
TO=$(resolve_bound) || { echo "phase1: $(bound_missing_message)"; exit 1; }

echo "--- phase 1 exit run at $(git rev-parse --short HEAD 2>/dev/null || echo '?'), release $(sed -n 's/^release: *//p' release.yaml)"

# --- the forge lines (fast) -------------------------------------------------------------------
if command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then
  run_check line-2-suite python3 -I scripts/exit_checks.py suite-ci line-2-suite
  run_check line-3-suite python3 -I scripts/exit_checks.py suite-ci line-3-suite
  run_check A6-1-protection python3 -I scripts/exit_checks.py protection
  run_check A6-2-owner-actions python3 -I scripts/exit_checks.py owner-actions
  run_check A6-3-kernel-tag-gate python3 -I scripts/exit_checks.py kernel-gate
else
  for c in line-2-suite line-3-suite line-5-suite A6-1-protection A6-2-owner-actions A6-3-kernel-tag-gate; do
    record "NOT RUN $c (gh is not installed or not signed in: the forge cannot be read)"
  done
fi
run_check A6-4-operator-guide python3 -I scripts/exit_checks.py operator-guide

# --- line 5: the buyer_restored email (R39) ---------------------------------------------------
# The suite half: oaf-api's test_buyer_restored_emails_publisher_admins_once (Task 19b, the module
# event worker, oaf-api#14) reported PASSED in the pinned commit's CI. The live half is an e2e line
# (line-5, below with the install lines): a buyer restored on the throwaway stack and its
# buyer_restored mail read at the mail catcher, which only the running worker and the API's SMTP
# delivery together can put there.
if command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then
  run_check line-5-suite python3 -I scripts/exit_checks.py suite-ci line-5-suite \
    "an oaf-api release containing oaf-api#339 (oaf-api#14), pinned in release.yaml"
fi

# --- line 6: backup, restore and the restore drill (6.15) -------------------------------------
# The commands are oaf-admin's (M17 section 2b), built in oaf-api; the release gate drives them
# (glue#146). Read from the pinned image itself, never from a local build.
api_image=$(python3 -I scripts/gen_compose.py --images release.yaml | grep '/oaf-api@') || api_image=""
need="backup restore upgrade-check restore-drill"
if [ -z "$api_image" ]; then
  record "NOT RUN line-6 release.yaml names no api image"
elif ! command -v docker >/dev/null; then
  record "NOT RUN line-6 docker not found: the pinned api's oaf-admin cannot be read"
elif ! help=$("$TO" 600 docker run --rm --network none --entrypoint oaf-admin "$api_image" --help 2>&1); then
  echo "$help" | tail -5
  record "NOT RUN line-6 could not run oaf-admin --help from the pinned api image"
else
  have=$(printf '%s\n' "$help" | sed -n 's/.*{\([a-z,-]*\)}.*/\1/p' | head -1 | tr ',' ' ')
  [ -n "$have" ] || have="<none read>"
  missing=""
  for c in $need; do case " $have " in *" $c "*) ;; *) missing="$missing $c" ;; esac; done
  if [ -n "$missing" ]; then
    record "NOT RUN line-6 PENDING oaf-api#134 (backup, restore; its install tests oaf-api#333), oaf-api#135 (upgrade-check), oaf-api#136 (restore-drill), then glue#146 (the release gate drives them): the pinned api's oaf-admin has [$have], lacks [${missing# }]"
  else
    # Every command ships: the release gate's restore drill and upgrade lines are the evidence.
    gate_project="oaf-smoke-exit1gate-$$"
    gate_log=$(mktemp "${TMPDIR:-/tmp}/oaf-exit-gate.XXXXXX")
    # The gate brings up and tears down its own stack: the same guard as the install lines' stack.
    if ! guard=$(python3 -I scripts/exit_checks.py project-ok "$gate_project" 2>&1); then
      echo "$guard" > "$gate_log"; gate_rc=99
      echo "phase1: $guard"
    else
      OAF_SMOKE_PROJECT="$gate_project" scripts/release_gate.sh > "$gate_log" 2>&1
      gate_rc=$?
    fi
    # The gate's exit status and both of its lines decide; a PASS line from a gate that exited
    # non-zero is not a pass.
    [ "$gate_rc" -eq 0 ] || tail -20 "$gate_log"
    run_check line-6 python3 -I scripts/exit_checks.py gate-result "$gate_rc" "$gate_log"
    rm -f "$gate_log"
  fi
fi

# --- lines 1-5: the install, on a fresh throwaway stack ---------------------------------------
if [ "${OAF_EXIT_STACK:-1}" = 0 ]; then
  for n in 1 2 3 4 5; do record "NOT RUN line-$n the stack was skipped (OAF_EXIT_STACK=0)"; done
else
  project="${OAF_EXIT_PROJECT:-oaf-smoke-exit1-$$}"
  # Only the run's own project, and only a new one: first_run.sh tears its project down with its
  # volumes, so a kept stack's name here would destroy that stack.
  if ! guard=$(python3 -I scripts/exit_checks.py project-ok "$project" 2>&1); then
    echo "phase1: $guard"
    echo "phase 1 exit: FAIL (refused to run the stack)"
    exit 1
  fi
  log=$(mktemp "${TMPDIR:-/tmp}/oaf-exit-e2e.XXXXXX")
  # A key that exists for this run only: the model stub requires it, and line 4 looks for it.
  stub_key="sk-PLANTED-exit-$(python3 -I -c 'import secrets; print(secrets.token_hex(12))')"
  echo "phase1: the install lines on project $project (torn down afterwards)"
  OAF_FIRSTRUN_SUITE=exit_phase1 OAF_FIRSTRUN_PROJECT="$project" OAF_FIRSTRUN_KEEP=0 OAF_SLICE_STUB_KEY="$stub_key" \
    scripts/first_run.sh 2>&1 | tee "$log" | grep -vE '^EXIT-LINE '
  e2e_rc=${PIPESTATUS[0]}
  while IFS= read -r l; do record "$l"; done < <(python3 -I scripts/exit_checks.py markers "$log")
  if [ "$e2e_rc" -ne 0 ] && ! grep -qE '^EXIT-LINE (FAIL|NOT RUN) ' "$log"; then
    # Every line printed PASS and the run still failed (teardown, the browser container): say so.
    record "FAIL e2e scripts/first_run.sh exited $e2e_rc after its lines"
  fi
  rm -f "$log"
fi

echo "--- phase 1 exit run"
printf '%s\n' "${results[@]}"
for r in "${results[@]}"; do
  case "$r" in PASS*) ;; *) echo "phase 1 exit: FAIL"; exit 1 ;; esac
done
echo "phase 1 exit: PASS"
