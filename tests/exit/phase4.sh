#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# The phase 4 exit run (glue#85, plan Task 14), the automated half. One command:
#
#   tests/exit/phase4.sh
#
# It prints the plan's four exit lines, each `EXIT-LINE <line>: PASS`, `FAIL -- <why>` or
# `NOT RUN -- <why>`, and exits non-zero unless all four are PASS. NOT RUN fails like FAIL.
#
#   line-1  workflow end to end, inspected node by node (exit check E1): Task 10's suite
#           (tests/integration/test_phase4_workflows.py through scripts/first_run.sh,
#           OAF_FIRSTRUN_SUITE=phase4, on the model stub: the end-to-end workflow, inspected through
#           its step events and listRunSteps, the respond-to-webhook, inbound-email and compose
#           checks), then the real-user workflows E2E (glue#416,
#           tests/integration/test_phase4_workflows_live.py: built, run and inspected in the browser,
#           its agent answering from a real model).
#   line-2  restart during an approval, approved from a chat message (exit check E2): a run waits on
#           its approval, api, api-internal, orchestrator and orchestrator-worker restart, and it is
#           approved from the link in a Mattermost message
#           (test_restart_during_approval_answered_from_mattermost); it resumes and succeeds with its
#           approval spent once. Line 2 is Mattermost only (scope decision on glue#85, 2026-11-26):
#           the Telegram case is in the backlog (oaf-api#534, its bot token goes in the URL path and
#           needs an M10 ruling first). It is printed after the four lines as
#           `EXIT-LINE telegram-approval: NOT IN SCOPE -- oaf-api#534 (...)`, never PASS, and it
#           does not fail the run; what its test did is shown in that line for information only.
#   line-3  the assistant's workflow exit test (plan Task 8b), live: the install's assistant builds
#           the three sample workflows from their descriptions (tests/exit/assistant/workflows/),
#           every expression checks, and each passes its tests
#           (tests/exit/assistant/run_assistant_workflow_exit.py).
#   line-4  the restore drill with published workflows (plan Task 9b): the install backed up with
#           `oaf-admin backup`, restored onto a fresh stack, and its published workflows and their
#           triggers there and running (tests/exit/restore_workflows.py).
#
# Lines 1 (its live half) and 3 need a tenant test key: OAF_LIVE_KEY, read from the environment only
# (never an argument, never printed), with OAF_LIVE_MODEL and, when not openrouter,
# OAF_LIVE_PROVIDER. Without it those lines are NOT RUN, and the run fails. Never in CI: the install
# is kept for lines 1, 3 and 4 (scripts/first_run.sh refuses a kept install there), and torn down by
# this script afterwards, pass or fail.
#
# Heavy: the runner host, the build host or the self-hosted runner only. The install is a compose project of its
# own (OAF_FIRSTRUN_PROJECT, default oaf-firstrun-p4exit-<pid>), which must not exist yet, since it
# is torn down with its volumes; line 4's fresh stack is `<project>-restored`, torn down by line 4.
set -u
set -o pipefail
cd "$(dirname "$0")/../.."

[ $# -eq 0 ] || { echo "phase4: takes no arguments (settings are environment variables), got: $*"; exit 2; }
command -v python3 >/dev/null || { echo "phase4: python3 not found"; exit 1; }
command -v docker >/dev/null || { echo "phase4: docker not found"; exit 1; }

PROJECT="${OAF_FIRSTRUN_PROJECT:-oaf-firstrun-p4exit-$$}"
case "$PROJECT" in oaf-firstrun-*|oaf-smoke-*) ;; *)
  echo "phase4: OAF_FIRSTRUN_PROJECT must start with oaf-firstrun- or oaf-smoke-, not '$PROJECT'"; exit 1 ;;
esac
# The install is torn down with its volumes, so it must be this run's own.
for p in "$PROJECT" "$PROJECT-restored"; do
  if ! existing=$(docker ps -aq --filter "label=com.docker.compose.project=$p" 2>/dev/null); then
    echo "phase4: could not ask docker whether project $p exists"; exit 1
  fi
  [ -z "$existing" ] || { echo "phase4: project $p already has containers; pick a new OAF_FIRSTRUN_PROJECT"; exit 1; }
done

for b in "${OAF_P4_ASSISTANT_BUDGET_S:-2400}" "${OAF_P4_RESTORE_BUDGET_S:-1800}"; do
  case "$b" in ''|*[!0-9]*) echo "phase4: OAF_P4_ASSISTANT_BUDGET_S and OAF_P4_RESTORE_BUDGET_S are whole seconds, not '$b'"; exit 2 ;; esac
done

KEEP_DIR="$HOME/.oaf-firstrun/$PROJECT"
WORK=$(mktemp -d "${TMPDIR:-/tmp}/oaf-p4exit.XXXXXX") || { echo "phase4: mktemp"; exit 1; }
JUNIT="$WORK/junit.xml"
LIVE=0
[ -n "${OAF_LIVE_KEY:-}" ] && LIVE=1

teardown() {
  if [ -x "$KEEP_DIR/teardown.sh" ]; then
    "$KEEP_DIR/teardown.sh" --volumes || echo "WARN: teardown of $PROJECT did not finish; see above" >&2
  fi
  # The runner's boxes are not compose services: removed by its labels for THIS install only.
  local ids
  ids=$(docker ps -aq --filter label=org.openagenticframework.managed=oaf-runner \
    --filter "label=org.openagenticframework.install=$PROJECT" 2>/dev/null)
  [ -z "$ids" ] || printf '%s\n' "$ids" | xargs -r docker rm -f >/dev/null 2>&1
  ids=$(docker network ls -q --filter label=org.openagenticframework.managed=oaf-runner \
    --filter "label=org.openagenticframework.install=$PROJECT" 2>/dev/null)
  [ -z "$ids" ] || printf '%s\n' "$ids" | xargs -r docker network rm >/dev/null 2>&1
  # The keep directory holds the admin's sign-in; it goes with the stack.
  rm -rf "$KEEP_DIR" "$WORK"
}
trap teardown EXIT

# junit_line <test>...: the verdict of those tests in the suite's junit record.
junit_line() { python3 -I tests/exit/phase4_lines.py "$JUNIT" "$@"; }

# script_line <log> <exit status>: a line script's verdict from its last `RESULT:` line, which
# must agree with its exit status; a script that printed no verdict is a FAIL.
script_line() {
  local result
  result=$(grep -E '^RESULT: ' "$1" | tail -n 1 | sed 's/^RESULT: //')
  if [ -z "$result" ]; then
    echo "FAIL -- it exited $2 and printed no RESULT line"
  elif [ "$result" = PASS ] && [ "$2" -ne 0 ]; then
    echo "FAIL -- it printed PASS but exited $2"
  elif [ "$result" != PASS ] && [ "$2" -eq 0 ]; then
    echo "FAIL -- it exited 0 but printed: $result"
  else
    echo "$result"
  fi
}

# --- the install and Task 10's suite -----------------------------------------------------------
echo "phase4: install and workflow suite, project $PROJECT"
OAF_FIRSTRUN_SUITE=phase4 OAF_FIRSTRUN_PROJECT="$PROJECT" OAF_FIRSTRUN_KEEP=1 \
  OAF_P4_JUNIT="$JUNIT" OAF_P4_EXIT_LINES=1 scripts/first_run.sh
rc=$?
echo "phase4: scripts/first_run.sh exited $rc (each line below reads its own tests' verdicts)"
INSTALLED=1
if [ ! -f "$KEEP_DIR/admin.txt" ] || [ ! -f "$JUNIT" ]; then
  INSTALLED=0
  why="the install did not reach the suite (scripts/first_run.sh exited $rc; no sign-in or junit record)"
fi

# --- line 1 ------------------------------------------------------------------------------------
if [ "$INSTALLED" = 0 ]; then
  line1="FAIL -- $why"
else
  line1=$(junit_line test_exit_check_workflow_end_to_end test_respond_to_webhook_answers_the_caller \
    test_inbound_email_profile_starts_a_run test_compose_up_has_no_new_required_setting)
  if [ "$line1" = PASS ]; then
    if [ "$LIVE" = 0 ]; then
      line1="NOT RUN -- the suite passed; its live half needs OAF_LIVE_KEY (a tenant test key, with OAF_LIVE_MODEL)"
    else
      echo "phase4: line 1, the real-user workflows E2E on the kept install"
      OAF_LIVE=1 OAF_LIVE_KEEP_DIR="$KEEP_DIR" python3 -I tests/integration/test_phase4_workflows_live.py \
        > "$WORK/live.log" 2>&1
      lrc=$?
      cat "$WORK/live.log"
      # A skipped test exits 0: a skip here means the gate did not run, which is not a pass.
      if [ "$lrc" -ne 0 ]; then
        line1="FAIL -- the real-user workflows E2E exited $lrc"
      elif grep -q 'skipped' "$WORK/live.log"; then
        line1="FAIL -- the real-user workflows E2E skipped instead of running"
      fi
    fi
  fi
fi

# --- line 2 ------------------------------------------------------------------------------------
if [ "$INSTALLED" = 0 ]; then
  line2="FAIL -- $why"
else
  line2=$(junit_line test_restart_during_approval_answered_from_mattermost)
fi
# Not part of line 2 (see the header): informational, never PASS, never fails the run.
telegram_seen="the install did not reach the suite"
if [ "$INSTALLED" = 1 ]; then
  telegram_seen=$(junit_line test_restart_during_approval_answered_from_telegram | cut -c1-200)
  # Never the word PASS on this line, whatever the test did: it is not an exit line.
  case "$telegram_seen" in PASS) telegram_seen="its test ran and passed, not counted" ;;
    *) telegram_seen="its test: ${telegram_seen//PASS/pass}" ;; esac
fi

# --- line 3 ------------------------------------------------------------------------------------
if [ "$INSTALLED" = 0 ]; then
  line3="FAIL -- $why"
elif [ "$LIVE" = 0 ]; then
  line3="NOT RUN -- OAF_LIVE_KEY is not set (a tenant test key, with OAF_LIVE_MODEL)"
else
  echo "phase4: line 3, the assistant builds the three sample workflows"
  OAF_EXIT_KEEP_DIR="$KEEP_DIR" OAF_EXIT_BUDGET_S="${OAF_P4_ASSISTANT_BUDGET_S:-2400}" \
    timeout "$(( ${OAF_P4_ASSISTANT_BUDGET_S:-2400} + 120 ))" \
    python3 -I tests/exit/assistant/run_assistant_workflow_exit.py > "$WORK/line3.log" 2>&1
  l3rc=$?
  cat "$WORK/line3.log"
  line3=$(script_line "$WORK/line3.log" "$l3rc")
fi

# --- line 4 ------------------------------------------------------------------------------------
if [ "$INSTALLED" = 0 ]; then
  line4="FAIL -- $why"
else
  echo "phase4: line 4, backup, restore onto a fresh stack, published workflows run there"
  OAF_EXIT_KEEP_DIR="$KEEP_DIR" OAF_EXIT_PROJECT="$PROJECT" OAF_EXIT_BUDGET_S="${OAF_P4_RESTORE_BUDGET_S:-1800}" \
    timeout "$(( ${OAF_P4_RESTORE_BUDGET_S:-1800} + 300 ))" \
    python3 -I tests/exit/restore_workflows.py > "$WORK/line4.log" 2>&1
  l4rc=$?
  cat "$WORK/line4.log"
  line4=$(script_line "$WORK/line4.log" "$l4rc")
fi

echo "--- phase 4 exit"
bad=0
for n in 1 2 3 4; do
  v="line$n"
  echo "EXIT-LINE line-$n: ${!v}"
  [ "${!v}" = PASS ] || bad=1
done
echo "EXIT-LINE telegram-approval: NOT IN SCOPE -- oaf-api#534 (out of the phase 4 exit by the scope decision on glue#85; $telegram_seen)"
exit "$bad"
