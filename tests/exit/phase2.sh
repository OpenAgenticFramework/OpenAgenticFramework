#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# The phase 2 exit run (glue#74, plan Task 14), on the exact pins of release.yaml. One command:
#
#   tests/exit/phase2.sh
#
# Every check prints one line, PASS <check> <what>, FAIL <check> <why> or NOT RUN <check> <why>, and
# the run exits non-zero unless every line is PASS. NOT RUN fails like FAIL: a check that could not
# run has shown nothing. The phase 2 exit record says which exit line each check shows.
#
#   E1-suite E2-suite E4-suite E6-suite E7-suite E8-suite
#                    the test each exit line names, run by id at the commit release.yaml pins for
#                    its piece (tests/exit/pinned_suite.sh): those repositories' CI runs `pytest -q`,
#                    which names no passing test, so their logs cannot show it
#   E3-suite         oaf-api's file isolation test reported PASSED, by name, in the `isolation` job's
#                    log on the pinned commit
#   gate             the release gate (scripts/release_gate.sh): compose up on the exact pins, the
#                    restore drill and the upgrade from the previous release; its smoke runs the
#                    diagnostic E2E on a fresh install, which gives E1-live, E4-webhook and E8-live
#   E5               the chaos negative control, then chaos_restart_whole_platform_mid_run
#                    (OAF_CHAOS_REPEAT repetitions, default the plan's 10), each on a fresh install
#   E9, E2-live      the separate-hosts topology gate (tests/topology/run.sh)
#   guard-phase-2    `python -m oaf_api.db.guard --phase 2` on a database every module's chain was
#                    migrated into by compose's own one-shots
#   G-protection     `main` protected with the required checks on every repository with code
#   G-kernel-gate    every kernel tag the release pins went through oaf-kernel's tag gate
#
# Needs what scripts/release_gate.sh, scripts/first_run.sh and tests/topology/run.sh need (Docker
# Engine 26+ with WireGuard, Compose v2, ghcr.io read access, curl, ip), git over SSH and uv for the
# pinned suites, and `gh` signed in with read access to the organization. Heavy: the runner host, the build host
# or the self-hosted runner only. Every stack it brings up is a new project of its own
# (oaf-smoke-exit2*-<pid>, oaf-smoke-topo-exit2-<pid>), refused if it exists, and torn down.
#
# Optional: OAF_EXIT_DEADLINE  the whole run's deadline in seconds (default 7000, under 2 hours).
#             Each step gets the budget that is left (less a reserve for teardown) as its own
#             timeout; once it is spent, every check not yet run prints `NOT RUN <check> deadline`,
#             which fails the run. The whole exit takes longer than one deadline on a busy host, so
#             run it as several processes with OAF_EXIT_ONLY, for example
#               OAF_EXIT_ONLY="forge suites guard chaos" tests/exit/phase2.sh
#               OAF_EXIT_ONLY="gate topology" tests/exit/phase2.sh
#             and count the union of their lines (the phase 2 exit record, Results)
#           OAF_EXIT_ONLY="forge suites gate chaos topology guard"
#             run only these groups (a group left out prints nothing, so a partial run is never a
#             full one: the record says which groups each run covered)
#           OAF_CHAOS_REPEAT  repetitions of the chaos scenario (default 10)
set -u
set -o pipefail
cd "$(dirname "$0")/../.."

results=()
record() { results+=("$1"); echo "$1"; }
run_check() {
  local label="$1"; shift
  local out rc line
  out=$("$@" 2>&1); rc=$?
  printf '%s\n' "$out" | grep -vE '^(PASS|FAIL|NOT RUN) ' | tail -8
  local got=0
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    got=1
    if [ "$rc" -ne 0 ] && [ "${line#PASS}" != "$line" ] && [ "$(printf '%s\n' "$out" | grep -cE '^(PASS|FAIL|NOT RUN) ')" -eq 1 ]; then
      line="FAIL $label (printed PASS but exited $rc)"
    fi
    record "$line"
  done < <(printf '%s\n' "$out" | grep -E '^(PASS|FAIL|NOT RUN) ')
  [ "$got" = 1 ] || record "NOT RUN $label (the check printed no result, exit $rc)"
}
want() { case " ${OAF_EXIT_ONLY:-forge suites gate chaos topology guard} " in *" $1 "*) return 0 ;; esac; return 1; }
project_ok() {
  local guard
  guard=$(python3 -I scripts/exit_checks.py project-ok "$1" 2>&1) || { echo "phase2: $guard"; return 1; }
}

command -v python3 >/dev/null || { echo "phase2: python3 not found"; exit 1; }
# Everything this run prints, the tails of failing logs included, goes through the redactor, so a
# connection string or password in a failing command's output never reaches the terminal or a record.
exec > >(python3 -I -u scripts/exit_checks.py redact) 2>&1
# shellcheck source=scripts/lib/bound.sh
. scripts/lib/bound.sh
TO=$(resolve_bound) || { echo "phase2: $(bound_missing_message)"; exit 1; }
DEADLINE_S="${OAF_EXIT_DEADLINE:-7000}"
case "$DEADLINE_S" in ''|*[!0-9]*) echo "phase2: OAF_EXIT_DEADLINE must be a number of seconds"; exit 1 ;; esac
[ "$DEADLINE_S" -le 7200 ] || { echo "phase2: OAF_EXIT_DEADLINE is at most 7200 (two hours); split long groups with OAF_EXIT_ONLY"; exit 1; }
RESERVE_S=240   # left for the teardown of whatever step was running when the deadline hit
# budget <seconds wanted>: the timeout a step may take, the smaller of what it wants and what is
# left of the run's deadline; fails when nothing is left.
budget() {
  local left=$((DEADLINE_S - SECONDS - RESERVE_S))
  [ "$left" -gt 0 ] || return 1
  if [ "$1" -lt "$left" ]; then echo "$1"; else echo "$left"; fi
}
out_of_time() {
  local c
  for c in "$@"; do
    record "NOT RUN $c deadline (OAF_EXIT_DEADLINE=${DEADLINE_S}s spent; run this group alone with OAF_EXIT_ONLY)"
  done
}

work=$(mktemp -d "${TMPDIR:-/tmp}/oaf-exit2.XXXXXX") || { echo "phase2: mktemp"; exit 1; }
trap 'rm -rf "$work"' EXIT

echo "--- phase 2 exit run at $(git rev-parse --short HEAD 2>/dev/null || echo '?'), release $(sed -n 's/^release: *//p' release.yaml), groups: ${OAF_EXIT_ONLY:-all}"
have_gh=0
command -v gh >/dev/null && b=$(budget 30) && "$TO" "$b" gh auth status >/dev/null 2>&1 && have_gh=1

# --- the forge lines (fast) -------------------------------------------------------------------
if want forge; then
  if [ "$have_gh" = 1 ]; then
    if b=$(budget 300); then run_check E3-suite "$TO" "$b" python3 -I scripts/exit_checks.py suite-ci E3-suite; else out_of_time E3-suite; fi
    if b=$(budget 300); then run_check G-protection "$TO" "$b" python3 -I scripts/exit_checks.py protection G-protection; else out_of_time G-protection; fi
    if b=$(budget 300); then run_check G-kernel-gate "$TO" "$b" python3 -I scripts/exit_checks.py kernel-gate G-kernel-gate; else out_of_time G-kernel-gate; fi
  else
    for c in E3-suite G-protection G-kernel-gate; do
      record "NOT RUN $c (gh is not installed or not signed in: the forge cannot be read)"
    done
  fi
fi

# --- the pinned suites ------------------------------------------------------------------------
if want suites; then
  for c in E1-suite E2-suite E4-suite E6-suite E7-suite E8-suite; do
    if b=$(budget 2400); then run_check "$c" "$TO" "$b" tests/exit/pinned_suite.sh "$c"
    else out_of_time "$c"; fi
  done
fi

# --- the guard at phase 2, on a database every module's chain was migrated into ---------------
if want guard; then
  gp="oaf-smoke-exit2guard-$$"
  if ! gb=$(budget 1200); then
    out_of_time guard-phase-2
  elif project_ok "$gp"; then
    # shellcheck source=scripts/lib/subnets.sh
    . scripts/lib/subnets.sh
    if ! pick_subnets; then
      record "NOT RUN guard-phase-2 could not pick free subnets inside 172.28.0.0/16"
    else
      gdc() { docker compose -p "$gp" -f compose.yaml "$@"; }
      glog="$work/guard.log"
      if "$TO" "$gb" docker compose -p "$gp" -f compose.yaml up -d migrate-triggers > "$work/guard-up.log" 2>&1; then
        state=""
        for _ in $(seq 1 150); do
          budget 1 >/dev/null || break
          state=$(gdc ps -a --format '{{.State}} {{.ExitCode}}' migrate-triggers 2>/dev/null | head -1)
          case "$state" in exited*) break ;; esac
          sleep 2
        done
        if [ "$state" = "exited 0" ] && ! gb=$(budget 300); then
          out_of_time guard-phase-2
        elif [ "$state" = "exited 0" ]; then
          "$TO" "$gb" docker compose -p "$gp" -f compose.yaml run --rm --no-deps -T --entrypoint sh migrate-api -c \
            'pw=$(cat /run/oaf/secrets/oaf_owner.password); exec python -m oaf_api.db.guard --phase 2 --database-url "postgresql://oaf_owner:$pw@postgres:5432/oaf"' \
            > "$glog" 2>&1
          run_check guard-phase-2 python3 -I scripts/exit_checks.py guard-result "$?" "$glog"
        else
          gdc logs --no-color --tail 30 migrate-api migrate-runner migrate-orchestrator migrate-triggers 2>&1 | tail -40
          record "FAIL guard-phase-2 the migrations did not finish (migrate-triggers: '${state:-none}')"
        fi
      else
        tail -20 "$work/guard-up.log"
        record "NOT RUN guard-phase-2 compose up of the migrations failed"
      fi
      "$TO" 300 docker compose -p "$gp" -f compose.yaml down -v --remove-orphans >/dev/null 2>&1 \
        || echo "WARN: teardown of $gp failed; remove it by hand" >&2
    fi
  else
    record "NOT RUN guard-phase-2 refused the project $gp"
  fi
fi

# --- the release gate: compose up on the pins, restore drill, upgrade; its smoke's diagnostic E2E
if want gate; then
  gate_project="oaf-smoke-exit2gate-$$"
  gate_log="$work/gate.log"
  if ! b=$(budget 5400); then
    echo "deadline" > "$gate_log"; gate_rc=124
  elif project_ok "$gate_project"; then
    # The repo slice E2E is no exit line, and its GitHub stub takes port 443 on this host, which
    # the glue CI's repo slice and factory jobs also take: it stays with CI's "E2E (repo slice)" job
    # (OAF_EXIT_REPO_SLICE=1 runs it here too, on a host with no CI run active).
    OAF_SMOKE_REPO_SLICE="${OAF_EXIT_REPO_SLICE:-0}" OAF_SMOKE_PROJECT="$gate_project" \
      "$TO" "$b" scripts/release_gate.sh > "$gate_log" 2>&1
    gate_rc=$?
  else
    echo "refused the project $gate_project" > "$gate_log"; gate_rc=99
  fi
  [ "$gate_rc" -eq 0 ] || tail -30 "$gate_log"
  grep -E '^(PASS|FAIL|NOT RUN) |^smoke: |^diagnostic: |^release gate' "$gate_log" | cut -c1-400
  if [ "$(cat "$gate_log")" = deadline ]; then
    out_of_time G-release-gate E1-live E4-webhook E8-live
  else
    run_check G-release-gate python3 -I scripts/exit_checks.py gate-result "$gate_rc" "$gate_log" G-release-gate
    run_check smoke python3 -I scripts/exit_checks.py smoke-lines "$gate_rc" "$gate_log"
  fi
fi

# --- E5: the chaos suite's whole-platform restart, after its negative control ----------------
if want chaos; then
  repeat="${OAF_CHAOS_REPEAT:-10}"
  ctl="oaf-smoke-exit2ctl-$$"; scen="oaf-smoke-exit2chaos-$$"
  ctl_log="$work/chaos-control.log"; chaos_log="$work/chaos.log"
  if ! b=$(budget 1800); then
    out_of_time E5
  elif project_ok "$ctl" && project_ok "$scen"; then
    OAF_FIRSTRUN_SUITE=chaos OAF_FIRSTRUN_PROJECT="$ctl" OAF_CHAOS_PLANT=skip_ledger \
      OAF_CHAOS_SCENARIOS=chaos_kill_box_mid_step OAF_CHAOS_REPEAT=2 \
      "$TO" "$b" scripts/first_run.sh > "$ctl_log" 2>&1
    ctl_rc=$?
    grep -E '^first-run: (PASS|FAIL)|CHAOS VIOLATION' "$ctl_log" | head -5
    if grep -q 'first-run: PASS chaos negative control' "$ctl_log" && ! b=$(budget 4800); then
      : > "$chaos_log"; chaos_rc=124; echo "phase2: the deadline was spent before the chaos scenario"
    elif grep -q 'first-run: PASS chaos negative control' "$ctl_log"; then
      OAF_FIRSTRUN_SUITE=chaos OAF_FIRSTRUN_PROJECT="$scen" OAF_CHAOS_SCENARIOS=chaos_restart_whole_platform_mid_run \
        OAF_CHAOS_REPEAT="$repeat" OAF_CHAOS_TIMEOUT_S=4200 OAF_CHAOS_LOG="$work/chaos-pytest.log" \
        "$TO" "$b" scripts/first_run.sh > "$chaos_log" 2>&1
      chaos_rc=$?
      cat "$work/chaos-pytest.log" >> "$chaos_log" 2>/dev/null
      grep -E 'chaos: chaos_restart_whole_platform_mid_run-rep|^first-run: (PASS|FAIL)|^=+ .*(passed|failed)' "$chaos_log" | sort -u | head -30
    else
      tail -20 "$ctl_log"; : > "$chaos_log"; chaos_rc=99
    fi
    run_check E5 python3 -I scripts/exit_checks.py chaos-result "$ctl_rc" "$ctl_log" "$chaos_rc" "$chaos_log" "$repeat"
  else
    record "NOT RUN E5 refused the chaos projects"
  fi
fi

# --- E9 and E2-live: the separate-hosts topology gate -----------------------------------------
if want topology; then
  tp="oaf-smoke-topo-exit2-$$"
  topo_log="$work/topology.log"
  if ! b=$(budget 3600); then
    echo "deadline" > "$topo_log"; topo_rc=124
  elif project_ok "$tp"; then
    OAF_TOPOLOGY_PROJECT="$tp" "$TO" "$b" tests/topology/run.sh > "$topo_log" 2>&1
    topo_rc=$?
  else
    echo "refused the project $tp" > "$topo_log"; topo_rc=99
  fi
  grep -E '^(PASS|FAIL|NOT RUN) |^topology gate' "$topo_log" | cut -c1-300
  if [ "$(cat "$topo_log")" = deadline ]; then out_of_time E9 E2-live
  else run_check topology python3 -I scripts/exit_checks.py topology-result "$topo_rc" "$topo_log"; fi
fi

# --- the verdict ------------------------------------------------------------------------------
echo "--- phase 2 exit results"
fails=0
for r in "${results[@]}"; do
  echo "$r" | cut -c1-700
  case "$r" in PASS*) ;; *) fails=$((fails + 1)) ;; esac
done
if [ "${#results[@]}" -eq 0 ]; then echo "phase 2 exit: FAIL (no check ran)"; exit 1; fi
if [ "$fails" -ne 0 ]; then echo "phase 2 exit: FAIL ($fails of ${#results[@]} not PASS)"; exit 1; fi
if [ -n "${OAF_EXIT_ONLY:-}" ]; then echo "phase 2 exit: PASS for groups [$OAF_EXIT_ONLY] only (${#results[@]} lines)"; exit 0; fi
echo "phase 2 exit: PASS (${#results[@]} lines)"
