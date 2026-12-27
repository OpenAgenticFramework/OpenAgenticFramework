#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# Phase 1 exit check line 1, end to end (glue#69): a fresh `docker compose up` of the generated
# compose.yaml, the setup link read from first-boot's log, and a real browser driving the setup
# screens to Home with no hand edits (e2e/first_run/test_first_run.py). Always tears down.
#
# Needs: Docker Engine 26+ with Compose v2, python3, curl, `ip`, and ghcr.io read access for the
# pinned images. The browser runs in the pinned Playwright image, so the host needs no browser.
#
# Optional: OAF_FIRSTRUN_PROJECT    compose project (oaf-firstrun-* or oaf-smoke-*; default per pid)
#           OAF_FIRSTRUN_STUB_ADDR  the host's private address the provider stub is published on
#                                   (default: the source address of the host's default route)
#           OAF_FIRSTRUN_SUITE      `first_run` (default), or `agent_slice`: the thin slice's E2E
#                                   (e2e/agent_slice/), which drives the same setup and then
#                                   publishes an agent and watches its run answer. It adds the model
#                                   stub (tests/fixtures/llm-stub/, profile `e2e`) on the same
#                                   private address, with a port of its own.
#                                   Or `repo_slice`: slice 2's E2E (e2e/repo_slice/), the same setup
#                                   and then an agent with tools that edits `acme/demo` and opens a
#                                   pull request. It adds the GitHub stub
#                                   (tests/fixtures/github-stub/) on the same address, port 443,
#                                   with a throwaway test CA the broker is told to trust, and runs
#                                   e2e/repo_slice/box_probe.py on this host for the checks that
#                                   need the container engine (needs `openssl` and `docker`).
#                                   Or `factory`: slice 4's E2E (e2e/factory/), the repo slice's
#                                   stack and probe, and then the factory driver (factory/driver/),
#                                   run beside the browser test with its own planted GitHub token,
#                                   takes a labelled issue through an implementer and a reviewer.
#                                   Or `exit_phase1`: the phase 1 exit run's install lines
#                                   (e2e/exit_phase1/, run by tests/exit/phase1.sh): the same setup,
#                                   then a buyer created by API, a provider key that is never
#                                   readable, the two tenants' isolation and the buyer_restored
#                                   mail, each printed as an `EXIT-LINE` result. Adds the model stub,
#                                   like `agent_slice`, and runs e2e/exit_phase1/db_fixture.py on
#                                   this host for line 5's one database step (needs `docker`).
#                                   Or `diagnostic`: phase 2 Task 11's smoke line
#                                   (e2e/diagnostic/), the same setup through step 6 and then the
#                                   built-in diagnostic run (`emit_log`, `brokered_call`, `succeed`)
#                                   against the diag-sink (tests/fixtures/diag-sink/, profile
#                                   `e2e`) on the same private address, port of its own; it prints
#                                   the event latency p95; then a header-key webhook trigger on
#                                   the diagnostic target, fired through /v1/hooks, whose run must
#                                   succeed.
#                                   Or `packages`: oaf-kernel#185's done-when (e2e/packages/): the
#                                   agent slice's setup and model stub, then two extension packages
#                                   signed for this run and installed by the operator, an agent
#                                   pinning one, a run whose box starts with it mounted, and the
#                                   runner's ask for an unpinned and an absent package refused alike.
#                                   Runs e2e/packages/pkg_fixture.py on this host (needs `docker`):
#                                   it signs with the release's api image and probes inside the
#                                   stack's `runner` container.
#                                   Or `chaos`: phase 2 Task 3c's chaos suite (tests/chaos/,
#                                   OpenAgenticFramework#72): the diagnostic suite's setup and
#                                   provider in the browser (e2e/chaos/), which hands an API key to
#                                   the suite through a 0600 file in a 0700 directory of this run's;
#                                   then the suite runs ON THIS HOST (it kills containers), with
#                                   pytest from tests/chaos/requirements.txt in a throwaway directory.
#                                   OAF_CHAOS_SCENARIOS (comma list, default all four) and
#                                   OAF_CHAOS_REPEAT (default 10) choose what runs;
#                                   OAF_CHAOS_TIMEOUT_S bounds it (default 6600).
#                                   OAF_CHAOS_PLANT=skip_ledger is the negative control: the
#                                   orchestrator skips the ledger (tests/chaos/plant/), and the line
#                                   passes only if `chaos_kill_box_mid_step` FAILS on a duplicated
#                                   effect. OAF_CHAOS_LOG, when set, receives the suite's output.
#                                   Or `phase4`: phase 4 Task 10's workflow suite
#                                   (tests/integration/test_phase4_workflows.py, exit check E1):
#                                   the same setup in the browser with the model stub as a provider
#                                   and the Mattermost stub (tests/fixtures/mattermost-stub/, https
#                                   with a CA made for this run, needs `openssl`) as the workspace's
#                                   chat, the admin's channel verified (e2e/phase4/), which hands
#                                   an API key to the suite the way the
#                                   chaos setup does; then the suite runs ON THIS HOST (it restarts
#                                   the api and orchestrator containers while a run waits), with
#                                   pytest from tests/chaos/requirements.txt in a throwaway
#                                   directory. OAF_P4_TIMEOUT_S bounds it (default 1800);
#                                   OAF_P4_LOG, when set, receives the suite's output.
#                                   OAF_P4_JUNIT, when set, receives its junit record.
#                                   Or `workflow_chaos`: phase 4 Task 11's workflow chaos suite
#                                   (tests/chaos/test_workflow_chaos.py, exit check E2,
#                                   OpenAgenticFramework#83): the phase 4 suite's stack, setup and
#                                   handoff exactly, with the model stub holding each answer 12 s
#                                   (OAF_SLICE_STUB_HOLD_S) so a fault lands while an agent node's
#                                   model call is in flight; then the suite runs ON THIS HOST (it
#                                   kills containers). OAF_WF_CHAOS_CASES (comma list, default all)
#                                   and OAF_WF_CHAOS_REPEAT (default 20) choose what runs;
#                                   OAF_WF_CHAOS_TIMEOUT_S bounds it (default 6600);
#                                   OAF_WF_CHAOS_LOG, when set, receives the suite's output.
#                                   The two artifact cases (#655) need the workflow box
#                                   (OAF_FIRSTRUN_WORKFLOW_BOX=build); OAF_WF_CHAOS_PLANT=
#                                   forget_write_key is their negative control, which must fail.
#                                   Or `phase3`: phase 3 Task 15's exit run (tests/integration/
#                                   test_phase3_exit.py, OpenAgenticFramework#79, with #76's
#                                   assistant exit test): the phase 4 suite's install and handoff,
#                                   plus the repo slice's GitHub stub (port 443, test CA) admitted
#                                   for route kind `connection`; then the suite runs ON THIS HOST
#                                   (it reads every container's log for the planted secrets).
#                                   OAF_P3_TIMEOUT_S bounds it (default 2400); OAF_P3_LOG, when
#                                   set, receives the suite's output. OAF_LIVE_KEY (a tenant test
#                                   key, on demand only) lets the assistant exit test run; without
#                                   it that check prints NOT RUN.
#           OAF_FIRSTRUN_KEEP=1     leave the stack up afterwards, pass or fail, for a person to use
#                                   by hand: the admin's sign-in (email, password and two-factor
#                                   secret) is written to a 0600 file under ~/.oaf-firstrun/<project>/
#                                   with this run's settings and the one command that tears it down.
#                                   OAF_API_PORT and OAF_UI_PORT, when set, are used rather than
#                                   picked, so a tunnel can name them. Never in CI.
#                                   The `first_run` suite also removes what only its check needed:
#                                   the stub provider, its egress allowlist entry and the two stub
#                                   containers, so the person starts with no provider. The other
#                                   suites keep theirs: later checks use them.
#           OAF_FIRSTRUN_PUBLIC_HOST  the address people will browse to from another machine: an IPv4
#                                   address of this host, or a name that also resolves here (default:
#                                   unset, `localhost`). The setup link, the allowed origin, the api
#                                   address the UI calls and the refresh cookie all follow it, as the
#                                   four settings of docs/operations/install.md do. Plain http, so
#                                   for a network you trust; the browser test runs at that address.
#
# The setup link is a bearer value. It goes from first-boot's log, through
# scripts/first_run_link.py, straight into the browser container's stdin: never into a file, a
# variable, an argument or this script's output. Logs printed on failure are passed through the
# same script's --redact.
set -u
set -o pipefail
cd "$(dirname "$0")/.."

# Why a 137 is spelled out: exit 137 is SIGKILL, and on a shared box the kernel's OOM killer is
# the usual sender. Two stub-using stacks can now coexist (#419), which means the loud
# `port is already allocated` that used to stop the second one no longer fires -- so a run that
# would once have been refused at `up` instead dies here with no reason attached. Naming the other
# stacks that were up is what turns that back into something a reader can act on.
killed_note() {
  [ "$1" = 137 ] || return 0
  local others
  others=$(docker ps --format '{{.Names}}' 2>/dev/null \
             | sed -E 's/-[a-z0-9-]+-[0-9]+$//' | sort -u \
             | grep -E '^oaf-(firstrun|smoke)' | grep -v "^${PROJECT}$" | tr '\n' ' ')
  echo "FAIL: exit 137 is SIGKILL; on this host that is usually the OOM killer."
  echo "      other OAF stacks up at that moment: ${others:-none}"
  echo "      a suite that runs agent boxes and another of the same kind do not fit on 31 GiB;"
  echo "      memory, not port 443, is what bounds concurrency since #419."
}

fail() { echo "FAIL: $*"; exit 1; }

# pull_image <image> <budget in seconds>: `docker pull`, tried again after a growing pause, so a name
# server that is away for a moment does not end the run (#48). The budget bounds all the attempts
# and pauses together. PULL_ATTEMPTS bounds a refusal that will not change (about two minutes).
PULL_ATTEMPTS=8
pull_image() {
  local image="$1" left="$2" attempt=0 pause=2 start out
  while :; do
    attempt=$((attempt + 1))
    start=$SECONDS
    out=$("$TO" "$left" docker pull -q "$image" 2>&1) && return 0
    printf '%s\n' "$out" | tail -3
    left=$((left - (SECONDS - start) - pause))
    if [ "$attempt" -ge "$PULL_ATTEMPTS" ] || [ "$left" -le 0 ]; then
      echo "first-run: gave up pulling $image after $attempt attempt(s)"
      return 1
    fi
    echo "first-run: pulling $image failed on attempt $attempt; trying again in ${pause}s"
    sleep "$pause"
    [ "$pause" -ge 32 ] || pause=$((pause * 2))
  done
}

write_teardown() {
  # Written EARLY -- as soon as the project name exists, before anything is brought up.
  #
  # It used to be written at the end of a successful install, so a run that died in between
  # left a kept stack with no way to remove it: a phase 3 install whose own suite failed left
  # 31 containers and a keep directory holding stack.env and nothing else, and they were
  # cleaned by hand (22 Nov 2026). The failure path is exactly the path that needs this file,
  # which is the argument for writing it first.
  #
  # Nothing stops it being written early: the ONE value baked in is the project name, and the
  # body finds containers, networks and volumes by the labels compose sets. A label filter
  # answers for a partial stack as well as a whole one, so a teardown written before the
  # stack exists removes however much of it came up.
  # The teardown removes the stack BY PROJECT LABEL, and does not re-read the compose files.
  #
  # It used to be `docker compose -p <project> <every -f> down -v --remove-orphans` sourcing
  # stack.env, and it could not run: compose interpolates every `${VAR}` in every file it is
  # handed, and stack.env carries a hand-maintained 13 while the phase 3 overlays reference 36.
  # It died on the first one it missed -- measured: "required variable OAF_P4_MM_TLS_DIR is
  # missing a value" -- and left all 31 containers up (glue#432).
  #
  # Adding the missing names was the obvious fix and the wrong one: the list goes stale at the next
  # overlay, with nothing to catch it until somebody tears down by hand. Extending the existing
  # `${!v:-}` loop would also write four secrets to disk (OAF_P3_OAUTH_CLIENT_SECRET,
  # OAF_P4_MM_TOKEN, OAF_SLICE2_GITHUB_TOKEN, OAF_SLICE_STUB_KEY) in order to delete containers.
  #
  # Compose finds a project's containers and networks by the labels it set, so the labels are all
  # that removing THOSE needs.
  #
  # **Volumes are listed and not removed unless asked.** `docker compose down -v` knows which
  # volumes the configuration declares `external` and leaves them alone; a label sweep cannot tell,
  # because a volume compose once created and a later config declares external carries the same
  # label. Deleting that is data loss, and not a trade worth making to tidy a test stack -- so
  # `--volumes` is the person's to pass, and the default says what it left.
  #
  # The project name is the ONE value baked in at generation time, and it goes through `%q`.
  # Everything else in the body expands when the teardown runs.
  {
    printf '%s\n' '#!/bin/bash'
    printf 'p=%q\n' "$PROJECT"
    printf '%s\n' '# Remove the kept stack named by $p below. Needs no variables: containers and networks are found'
    printf '%s\n' '# by the labels compose set (glue#432). Pass --volumes to remove its volumes too; without it they'
    printf '%s\n' '# are listed and left, because a label sweep cannot tell a project volume from one a config'
    printf '%s\n' '# declares external.'
    printf '%s\n' 'set -uo pipefail'
    printf '%s\n' 'want_volumes=0'
    printf '%s\n' '[ "${1:-}" = --volumes ] && want_volumes=1'
    printf '%s\n' 'f="label=com.docker.compose.project=$p"'
    printf '%s\n' '# Ask, then act, and keep the two apart: a query that could not run must never read as an empty'
    printf '%s\n' '# answer. `docker rm -f` exits 0 for a container that is already gone (measured: rc=0 with "No'
    printf '%s\n' '# such container" on stderr), so its own status says nothing either.'
    printf '%s\n' 'count() {'
    printf '%s\n' '  local out'
    printf '%s\n' '  if ! out=$(docker "$@" 2>/dev/null); then echo UNREADABLE; return; fi'
    printf '%s\n' '  printf %s "$out" | grep -c . || true'
    printf '%s\n' '}'
    printf '%s\n' 'ids=$(docker ps -aq --filter "$f" 2>/dev/null) || { echo "could not list containers of $p" >&2; exit 1; }'
    printf '%s\n' '# Stop before removing, as compose does, so a container gets its own shutdown.'
    printf '%s\n' '[ -n "$ids" ] && printf %s "$ids" | xargs -r docker stop -t 10 >/dev/null 2>&1'
    printf '%s\n' '[ -n "$ids" ] && printf %s "$ids" | xargs -r docker rm -fv >/dev/null 2>&1'
    printf '%s\n' 'nets=$(docker network ls -q --filter "$f" 2>/dev/null) || { echo "could not list networks of $p" >&2; exit 1; }'
    printf '%s\n' '[ -n "$nets" ] && printf %s "$nets" | xargs -r docker network rm >/dev/null 2>&1'
    printf '%s\n' 'vols=$(docker volume ls -q --filter "$f" 2>/dev/null) || { echo "could not list volumes of $p" >&2; exit 1; }'
    printf '%s\n' 'if [ "$want_volumes" = 1 ]; then'
    printf '%s\n' '  [ -n "$vols" ] && printf %s "$vols" | xargs -r docker volume rm >/dev/null 2>&1'
    printf '%s\n' 'elif [ -n "$vols" ]; then'
    printf '%s\n' '  echo "left $(printf %s "$vols" | grep -c .) volume(s) of $p; rerun with --volumes to remove them:"'
    printf '%s\n' '  printf '\''%s\n'\'' "$vols" | sed "s/^/  /"'
    printf '%s\n' 'fi'
    printf '%s\n' '# The workflow box image a test install built for its own root (glue#506), by its label.'
    printf '%s\n' 'fi_="label=org.openagenticframework.firstrun-project=$p"'
    printf '%s\n' 'imgs=$(docker image ls -q --filter "$fi_" 2>/dev/null) || { echo "could not list images of $p" >&2; exit 1; }'
    printf '%s\n' '[ -n "$imgs" ] && printf %s "$imgs" | sort -u | xargs -r docker image rm -f >/dev/null 2>&1'
    printf '%s\n' 'left=$(count ps -aq --filter "$f")'
    printf '%s\n' 'netsleft=$(count network ls -q --filter "$f")'
    printf '%s\n' 'volsleft=0'
    printf '%s\n' '[ "$want_volumes" = 1 ] && volsleft=$(count volume ls -q --filter "$f")'
    printf '%s\n' 'imgsleft=$(count image ls -q --filter "$fi_")'
    printf '%s\n' 'for n in "$left" "$netsleft" "$volsleft" "$imgsleft"; do'
    printf '%s\n' '  if [ "$n" = UNREADABLE ]; then'
    printf '%s\n' '    echo "could not read back what is left of $p, so this proves nothing" >&2'
    printf '%s\n' '    exit 1'
    printf '%s\n' '  fi'
    printf '%s\n' 'done'
    printf '%s\n' 'if [ "$left$netsleft$volsleft$imgsleft" != "0000" ]; then'
    printf '%s\n' '  echo "teardown did not finish: $left containers, $netsleft networks, $volsleft volumes, $imgsleft images still labelled $p" >&2'
    printf '%s\n' '  exit 1'
    printf '%s\n' 'fi'
    printf '%s\n' 'echo "removed the kept stack $p"'
  } > "$KEEP_DIR/teardown.sh"
  chmod +x "$KEEP_DIR/teardown.sh"
}


PROJECT="${OAF_FIRSTRUN_PROJECT:-oaf-firstrun-$$}"
# oaf-firstrun-* is the CI name; oaf-smoke-* is what a by-hand run on a shared box may use.
case "$PROJECT" in oaf-firstrun-*|oaf-smoke-*) ;; *) fail "project name must start with oaf-firstrun- or oaf-smoke-" ;; esac
PLAYWRIGHT_IMAGE="mcr.microsoft.com/playwright/python:v1.55.0-noble@sha256:640d578aae63cfb632461d1b0aecb01414e4e020864ac3dd45a868dc0eff3078"
DEADLINE_S=240
MAX_ITER=120
UP_TIMEOUT_S=300
DOWN_TIMEOUT_S=120
BROWSER_TIMEOUT_S=600
UP_ATTEMPTS=3

command -v curl >/dev/null || fail "curl not found"
command -v python3 >/dev/null || fail "python3 not found"
command -v ip >/dev/null || fail "ip not found"
# shellcheck source=scripts/lib/bound.sh
. "$(dirname "$0")/lib/bound.sh"
TO=$(resolve_bound) || fail "$(bound_missing_message)"
docker compose version >/dev/null 2>&1 || fail "docker compose v2 not found"
[ -f compose.yaml ] || fail "compose.yaml missing"

# Nothing tells the runner the engine socket's group: it reads it from the mounted socket at start
# (gen_compose.py RUNNER_START, OpenAgenticFramework#518), as on a plain `docker compose up`.
unset OAF_DOCKER_GID

SUITE="${OAF_FIRSTRUN_SUITE:-first_run}"
files=(-f compose.yaml -f e2e/first_run/compose.stub.yaml)
case "$SUITE" in
  first_run) TEST_NAME=test_clean_install_reaches_home_through_setup_with_no_hand_edits ;;
  # The model stub starts only under a profile, so a stray `-f` of its overlay starts nothing; the
  # profile goes in `files` because every compose call here has to name it, `down` included, or
  # that call does not see the service at all.
  agent_slice) TEST_NAME=test_slice_agent_run_answers_in_ui
               files+=(-f tests/fixtures/llm-stub/compose.yaml --profile e2e) ;;
  repo_slice) TEST_NAME="test_agent_edits_repository_and_opens_pr, test_forbidden_writes_from_inside_box_refused, test_wrong_token_fails_checkout"
              files+=(-f tests/fixtures/llm-stub/compose.yaml -f tests/fixtures/github-stub/compose.yaml --profile e2e) ;;
  factory) TEST_NAME=test_labelled_issue_gets_a_pull_request_and_a_review
           files+=(-f tests/fixtures/llm-stub/compose.yaml -f tests/fixtures/github-stub/compose.yaml --profile e2e) ;;
  exit_phase1) TEST_NAME=test_phase1_exit_lines
               files+=(-f tests/fixtures/llm-stub/compose.yaml --profile e2e) ;;
  packages) TEST_NAME=test_pinned_package_mounts_and_unpinned_is_refused
            files+=(-f tests/fixtures/llm-stub/compose.yaml --profile e2e) ;;
  diagnostic) TEST_NAME=test_diagnostic_run_succeeds
              files+=(-f tests/fixtures/diag-sink/compose.yaml --profile e2e) ;;
  chaos) TEST_NAME=test_chaos_install_handed_off
         files+=(-f tests/fixtures/diag-sink/compose.yaml --profile e2e)
         case "${OAF_CHAOS_PLANT:-}" in
           "") ;;
           skip_ledger) files+=(-f tests/chaos/plant.compose.yaml) ;;
           *) fail "OAF_CHAOS_PLANT is unset or skip_ledger, not '${OAF_CHAOS_PLANT}'" ;;
         esac ;;
  # Plus the inbound-email listener (`triggers-smtp`, profile `inbound-email`, oaf-triggers#38) on a
  # host port picked below, for the suite's inbound-email line.
  phase4) TEST_NAME=test_phase4_install_handed_off
          files+=(-f tests/fixtures/llm-stub/compose.yaml -f tests/fixtures/mattermost-stub/compose.yaml --profile e2e
                  --profile inbound-email) ;;
  # The phase 4 suite's install, set up the same way; only the model stub's hold differs.
  workflow_chaos) TEST_NAME=test_phase4_install_handed_off
                  files+=(-f tests/fixtures/llm-stub/compose.yaml -f tests/fixtures/mattermost-stub/compose.yaml --profile e2e)
                  export OAF_SLICE_STUB_HOLD_S="${OAF_SLICE_STUB_HOLD_S:-12}" ;;
  # The phase 4 install and handoff, with the GitHub stub beside it for the connection's tool.
  phase3) TEST_NAME=test_phase4_install_handed_off
          files+=(-f tests/fixtures/llm-stub/compose.yaml -f tests/fixtures/mattermost-stub/compose.yaml
                  -f tests/fixtures/github-stub/compose.yaml -f tests/fixtures/phase3/compose.yaml
                  -f tests/fixtures/mcp-stub/compose.yaml -f tests/fixtures/feed-stub/compose.yaml
                  --profile e2e)
          # The connection checks hold a run at its first model step while the box calls through
          # the broker, and a revoked call waits on one OAuth refresh (bounded at 30 s by oaf-api).
          export OAF_SLICE_STUB_GATE_S="${OAF_SLICE_STUB_GATE_S:-240}" ;;
  *) fail "OAF_FIRSTRUN_SUITE is first_run, agent_slice, repo_slice, factory, exit_phase1, packages, diagnostic, chaos, phase4, workflow_chaos or phase3, not '$SUITE'" ;;
esac
# The suites that bring up the phase 4 install (the Mattermost stub, its CA, the phase 4 setup).
P4_SETUP=""
case "$SUITE" in phase4|workflow_chaos|phase3) P4_SETUP=yes ;; esac
# The chaos suite's own directory (made below, after the cleanup trap is installed): the setup's
# handoff, the suite's pytest and its junit record.
CHAOS_DIR=""
[ "$SUITE" = chaos ] && { command -v docker >/dev/null || fail "docker not found"; }
# The phase 4 suite's own directory, the same shape as the chaos suite's and for the same reasons.
P4_DIR=""
[ -n "$P4_SETUP" ] && { command -v docker >/dev/null || fail "docker not found"; }
# The suites that bring up the GitHub stub, its test CA and the box probe.
GITHUB_STUB=""
case "$SUITE" in repo_slice|factory|phase3) GITHUB_STUB=yes ;; esac
# The factory driver's own GitHub token: planted, and looked for in both boxes and its logs.
OAF_FACTORY_DRIVER_TOKEN="${OAF_FACTORY_DRIVER_TOKEN:-ghp-PLANTED-driver}"
export OAF_FACTORY_DRIVER_TOKEN

# The repo slice's own preparation, before anything is brought up: the image the GitHub stub runs
# (the release's engine image, which carries git and the kernel's fake forge), a throwaway CA and a
# certificate for the two GitHub names and the stub's address, and the probe's exchange directory.
SLICE2_DIR=""
SECRETS_DIR=""
PROBE_PID=""
if [ -n "$GITHUB_STUB" ]; then
  command -v openssl >/dev/null || fail "openssl not found (the repo slice makes a test CA)"
  command -v docker >/dev/null || fail "docker not found"
  OAF_SLICE2_GITHUB_STUB_IMAGE=$(python3 -I -c '
import sys
sys.path.insert(0, "scripts")
from gen_compose import load
m = load("release.yaml")
engines = m.get("engines") or []
if not any(e.get("needs_git_checkout") for e in engines):
    sys.exit("the release pins no engine version with a git checkout (engines.json); the repo slice cannot run")
print(m["pieces"]["engines-minimal"]["image"])
') || fail "the repo slice's GitHub stub image"
  export OAF_SLICE2_GITHUB_STUB_IMAGE
  SLICE2_DIR=$(mktemp -d "${TMPDIR:-/tmp}/oaf-repo-slice.XXXXXX") || fail "mktemp"
  mkdir -p "$SLICE2_DIR/tls" "$SLICE2_DIR/xchg"
  export OAF_SLICE2_TLS_DIR="$SLICE2_DIR/tls"
  # Setup, then three runs, two of them held while the probe looks inside the box.
  BROWSER_TIMEOUT_S=1500
fi
# The exit run's one database fixture (e2e/exit_phase1/db_fixture.py, line 5): on this host, beside
# the browser, answering the test through a private exchange directory.
EXIT_DIR=""
FIXTURE_PID=""
if [ "$SUITE" = exit_phase1 ]; then
  command -v docker >/dev/null || fail "docker not found"
  EXIT_DIR=$(mktemp -d "${TMPDIR:-/tmp}/oaf-exit-fixture.XXXXXX") || fail "mktemp"
  chmod 700 "$EXIT_DIR" || fail "chmod on the fixture's exchange directory"
fi
# The packages suite's host fixture (e2e/packages/pkg_fixture.py), the same protocol as the exit
# run's: it signs the suite's packages with the release's api image and probes inside the runner.
PKG_DIR=""
PKG_PID=""
if [ "$SUITE" = packages ]; then
  command -v docker >/dev/null || fail "docker not found"
  PKG_DIR=$(mktemp -d "${TMPDIR:-/tmp}/oaf-packages-fixture.XXXXXX") || fail "mktemp"
  chmod 700 "$PKG_DIR" || fail "chmod on the fixture's exchange directory"
  # Setup, two installs and two runs.
  BROWSER_TIMEOUT_S=900
  OAF_PACKAGES_API_IMAGE=$(python3 -I -c '
import sys
sys.path.insert(0, "scripts")
from gen_compose import load
print(load("release.yaml")["pieces"]["api"]["image"])
') || fail "the packages suite's api image"
fi
dc() { docker compose -p "$PROJECT" "${files[@]}" "$@"; }

# Every log this script prints goes through here: bootstrap's own output reduced to its status
# lines (it prints the oaf_maint password once), and every setup link redacted.
logs_safe() {
  local s
  for s in $(dc config --services 2>/dev/null); do
    echo "--- $s"
    if [ "$s" = bootstrap ]; then
      dc logs --no-color bootstrap 2>&1 | grep -F 'oaf-migrate bootstrap:'
    else
      dc logs --no-color "$s" 2>&1 | python3 -I scripts/first_run_link.py --redact
    fi
  done
}

# Lower case only: a browser lower-cases the host in the Origin it sends, and the api compares it.
PUBLIC_HOST="${OAF_FIRSTRUN_PUBLIC_HOST:-}"
case "$PUBLIC_HOST" in
  *[!abcdefghijklmnopqrstuvwxyz0123456789.-]* | [.-]* | *[.-] | 0.0.0.0)
    fail "OAF_FIRSTRUN_PUBLIC_HOST is an IPv4 address or a lower-case host name, with no scheme, port or path, not '$PUBLIC_HOST'" ;;
esac

KEEP="${OAF_FIRSTRUN_KEEP:-0}"
case "$KEEP" in 0|1) ;; *) fail "OAF_FIRSTRUN_KEEP is 0 or 1, not '$KEEP'" ;; esac
[ "$KEEP" = 1 ] && [ -n "${CI:-}" ] && fail "OAF_FIRSTRUN_KEEP=1 is for a by-hand run, never CI"
KEEP_DIR="$HOME/.oaf-firstrun/$PROJECT"
if [ "$KEEP" = 1 ]; then
  # A directory left by an earlier kept run under this project name is moved aside, never reused
  # (glue#543). teardown.sh removes the stack and leaves this directory, and the browser suite
  # creates admin.txt exclusively, so a rebuild under the same name failed minutes in with
  # "File exists: '/keep/admin.txt'" after setup had already succeeded. Moving it rather than
  # deleting it keeps the old sign-in readable; an existing target fails loudly instead of being
  # moved INTO, which is what a bare `mv` onto a directory would do.
  if [ -e "$KEEP_DIR" ] || [ -L "$KEEP_DIR" ]; then
    KEEP_OLD="$KEEP_DIR.old.$(date +%s)"
    [ -e "$KEEP_OLD" ] || [ -L "$KEEP_OLD" ] && fail "$KEEP_OLD already exists; move it and run again"
    mv "$KEEP_DIR" "$KEEP_OLD" || fail "moving the previous $KEEP_DIR aside"
    echo "first-run: moved the previous $KEEP_DIR to $KEEP_OLD"
  fi
  mkdir -p "$KEEP_DIR" && chmod 700 "$KEEP_DIR" || fail "creating $KEEP_DIR"
  write_teardown
fi

cleanup() {
  docker rm -f "${PROJECT}-browser" >/dev/null 2>&1 || true
  [ -n "${SECRETS_DIR:-}" ] && rm -rf "$SECRETS_DIR"
  if [ -n "$SLICE2_DIR" ]; then
    touch "$SLICE2_DIR/xchg/stop" 2>/dev/null || true
    [ -n "$PROBE_PID" ] && { kill "$PROBE_PID" 2>/dev/null; wait "$PROBE_PID" 2>/dev/null; } || true
    docker rm -f "${PROJECT}-scan-control" >/dev/null 2>&1 || true
  fi
  if [ -n "$EXIT_DIR" ]; then
    touch "$EXIT_DIR/stop" 2>/dev/null || true
    [ -n "$FIXTURE_PID" ] && { kill "$FIXTURE_PID" 2>/dev/null; wait "$FIXTURE_PID" 2>/dev/null; } || true
    rm -rf "$EXIT_DIR"
  fi
  if [ -n "$PKG_DIR" ]; then
    touch "$PKG_DIR/stop" 2>/dev/null || true
    [ -n "$PKG_PID" ] && { kill "$PKG_PID" 2>/dev/null; wait "$PKG_PID" 2>/dev/null; } || true
    rm -rf "$PKG_DIR"
  fi
  [ -n "$CHAOS_DIR" ] && rm -rf "$CHAOS_DIR"
  [ -n "$P4_DIR" ] && rm -rf "$P4_DIR"
  [ -n "${P4_TLS:-}" ] && rm -rf "$P4_TLS"
  if [ "$KEEP" = 1 ]; then
    echo "first-run: KEPT project $PROJECT; sign-in and teardown in $KEEP_DIR/"
    # Only when there is something to dump, and with the destination QUOTED: a home directory
    # containing a space turns an unquoted redirect into "ambiguous redirect", so the hint would
    # fail for the person following it. A hint that cannot be pasted is worse than none.
    if docker ps -a --format '{{.Names}}' 2>/dev/null | grep -qx "${PROJECT}-postgres-1"; then
      echo "first-run: capture its history BEFORE you tear it down -- nothing else holds it:"
      printf 'first-run:   docker exec %s-postgres-1 pg_dump -U postgres -d oaf \\\n' "$PROJECT"
      printf 'first-run:     -t m09_orchestrator.runs -t m09_orchestrator.run_events \\\n'
      printf 'first-run:     -t m09_orchestrator.steps --data-only --inserts > %q\n' \
        "$KEEP_DIR/rows.sql"
    fi
    return 0
  fi
  # The overlay's port variables are required to render it; `down` needs a value, not this one.
  OAF_FIRSTRUN_STUB_ADDR="${OAF_FIRSTRUN_STUB_ADDR:-127.0.0.1}" OAF_FIRSTRUN_STUB_PORT="${OAF_FIRSTRUN_STUB_PORT:-1}" \
  OAF_SLICE_STUB_ADDR="${OAF_SLICE_STUB_ADDR:-127.0.0.1}" OAF_SLICE_STUB_PORT="${OAF_SLICE_STUB_PORT:-1}" \
  OAF_DIAG_SINK_ADDR="${OAF_DIAG_SINK_ADDR:-127.0.0.1}" OAF_DIAG_SINK_PORT="${OAF_DIAG_SINK_PORT:-1}" \
  OAF_SLICE2_GITHUB_ADDR="${OAF_SLICE2_GITHUB_ADDR:-127.0.0.1}" OAF_SLICE2_TLS_DIR="${OAF_SLICE2_TLS_DIR:-/nonexistent}" \
  OAF_SLICE2_GITHUB_STUB_IMAGE="${OAF_SLICE2_GITHUB_STUB_IMAGE:-none}" \
  OAF_P4_MM_ADDR="${OAF_P4_MM_ADDR:-127.0.0.1}" OAF_P4_MM_TLS_DIR="${OAF_P4_MM_TLS_DIR:-/nonexistent}" \
  OAF_P3_TLS_DIR="${OAF_P3_TLS_DIR:-/nonexistent}" \
  OAF_P3_FEED_ADDR="${OAF_P3_FEED_ADDR:-192.0.2.1}" OAF_P3_FEED_STUB_SUBNET="${OAF_P3_FEED_STUB_SUBNET:-192.0.2.0/26}" \
    "$TO" "$DOWN_TIMEOUT_S" docker compose -p "$PROJECT" "${files[@]}" down -v --remove-orphans >/dev/null 2>&1 \
    || echo "WARN: teardown of project $PROJECT failed; remove it by hand" >&2
  # Boxes are not compose services, so `down` leaves any box or per-run network a failed chaos
  # repetition left behind. Removed by the runner's labels for THIS install only (the install id
  # is the compose project), never by name or by any wider filter.
  if [ "$SUITE" = chaos ] || [ -n "$P4_SETUP" ]; then
    leftover=$(docker ps -aq --filter label=org.openagenticframework.managed=oaf-runner \
      --filter "label=org.openagenticframework.install=$PROJECT" 2>/dev/null)
    # shellcheck disable=SC2086
    [ -z "$leftover" ] || docker rm -f $leftover >/dev/null 2>&1 || true
    leftover=$(docker network ls -q --filter label=org.openagenticframework.managed=oaf-runner \
      --filter "label=org.openagenticframework.install=$PROJECT" 2>/dev/null)
    # shellcheck disable=SC2086
    [ -z "$leftover" ] || docker network rm $leftover >/dev/null 2>&1 || true
  fi
  [ -n "$SLICE2_DIR" ] && rm -rf "$SLICE2_DIR"
  # The workflow box image this run built (glue#506), by its label, after the down stopped its
  # containers. Only this project's: the label carries the project name.
  if [ -n "${WF_TAG:-}" ]; then
    wf_ids=$(docker image ls -q --filter "label=org.openagenticframework.firstrun-project=$PROJECT" 2>/dev/null | sort -u)
    # shellcheck disable=SC2086
    [ -z "$wf_ids" ] || docker image rm -f $wf_ids >/dev/null 2>&1 || echo "WARN: could not remove $WF_TAG" >&2
  fi
  # After the down, which reads this run's compose file from it.
  [ -n "${PLATFORM_DIR:-}" ] && rm -rf "$PLATFORM_DIR"
  return 0
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# Only now, with the trap in place, so no exit path can leave the handoff (an API key) behind. A
# SIGKILL still can: the chaos workflow points TMPDIR at a directory its always() step removes.
if [ "$SUITE" = chaos ]; then
  CHAOS_DIR=$(mktemp -d "${TMPDIR:-/tmp}/oaf-chaos.XXXXXX") || fail "mktemp"
  chmod 700 "$CHAOS_DIR" && mkdir -m 700 "$CHAOS_DIR/handoff" || fail "the chaos suite's directory"
fi
if [ -n "$P4_SETUP" ]; then
  P4_DIR=$(mktemp -d "${TMPDIR:-/tmp}/oaf-phase4.XXXXXX") || fail "mktemp"
  chmod 700 "$P4_DIR" && mkdir -m 700 "$P4_DIR/handoff" || fail "the phase 4 suite's directory"
fi

# --- where the provider stub listens --------------------------------------------------------
# Not on a compose network: the runner's egress refuses those by class and refuses an allowlist
# entry that overlaps them (ruling RA2). The host's own private LAN address is where an operator's
# on-premises Ollama would be, and is admitted by an allowlist entry like any other.
STUB_ADDR="${OAF_FIRSTRUN_STUB_ADDR:-$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -1)}"
[ -n "$STUB_ADDR" ] || fail "could not find the host's private address for the provider stub; set OAF_FIRSTRUN_STUB_ADDR"
python3 -I -c '
import ipaddress, sys
a = ipaddress.ip_address(sys.argv[1])
private = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
platform = [ipaddress.ip_network(n) for n in ("172.28.0.0/16", "172.30.0.0/16")]
if not any(a in n for n in private):
    sys.exit(f"{a} is not an RFC 1918 address; the egress allowlist admits only private targets")
if any(a in n for n in platform):
    sys.exit(f"{a} is inside a platform network (ruling RA2); the allowlist refuses it by design")
' "$STUB_ADDR" || fail "provider stub address"
export OAF_FIRSTRUN_STUB_ADDR="$STUB_ADDR" OAF_SLICE_STUB_ADDR="$STUB_ADDR"
export OAF_DIAG_SINK_ADDR="$STUB_ADDR"
echo "first-run: provider stub on $STUB_ADDR"



if [ -n "$P4_SETUP" ]; then
  # The Mattermost stub's TLS (tests/fixtures/mattermost-stub/compose.yaml): a CA for this run only
  # and one certificate it signs for the host's private address, the GitHub stub's pattern above.
  # World-readable, since the stub (UID 65534) and the runner read them from bind mounts; the
  # directory goes with the run.
  command -v openssl >/dev/null || fail "openssl not found (the phase 4 suite makes a test CA)"
  P4_TLS=$(mktemp -d "${TMPDIR:-/tmp}/oaf-phase4-tls.XXXXXX") || fail "mktemp"
  t="$P4_TLS"
  openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=oaf phase 4 test CA" \
    -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign" \
    -keyout "$t/ca.key" -out "$t/ca.pem" >/dev/null 2>&1 || fail "making the phase 4 test CA"
  openssl req -newkey rsa:2048 -nodes -subj "/CN=mattermost-stub" -keyout "$t/stub.key" -out "$t/stub.csr" >/dev/null 2>&1 \
    || fail "making the Mattermost stub's key"
  printf 'subjectAltName=IP:%s\nextendedKeyUsage=serverAuth\n' "$STUB_ADDR" > "$t/ext"
  openssl x509 -req -in "$t/stub.csr" -CA "$t/ca.pem" -CAkey "$t/ca.key" -CAcreateserial -days 1 \
    -extfile "$t/ext" -out "$t/stub.pem" >/dev/null 2>&1 || fail "signing the Mattermost stub's certificate"
  rm -f "$t/ca.key" "$t/stub.csr" "$t/ext" "$t/ca.srl"
  chmod 755 "$t" && chmod 644 "$t"/* || fail "permissions on the phase 4 test CA"
  export OAF_P4_MM_TLS_DIR="$t" OAF_P4_MM_ADDR="$STUB_ADDR"
  # The planted bot token: the stub, the browser (which configures the adapter) and the suite.
  export OAF_P4_MM_TOKEN="${OAF_P4_MM_TOKEN:-mm-PLANTED-phase4-bot-token}"
fi


# --- the per-run platform root (OpenAgenticFramework#401) ------------------------------------
# release.yaml names no platform root anybody holds yet (glue#77), so with it no platform package
# reaches a box: `oaf/assistant` stays unstored and every assistant run is `platform.unavailable`.
# The ruling on oaf-orchestrator#6 (point 2) gives E2E a throwaway root of its own instead. One
# container of the release's engine image (which carries oaf-box's build tool) makes an Ed25519
# key, signs oaf/builtin and oaf/assistant with it as oaf-box's release does, verifies both, and
# prints only the root's public fingerprint. The key exists in that container's shell and nowhere
# else: not a file, an argument, an output or a log line, and it is gone when the container exits.
# The fingerprint goes into a copy of release.yaml, which the generator turns into this run's
# compose file, so every service that pins the platform root pins this one; the signed mounts go
# to `migrate-api` through tests/fixtures/platform-root/compose.yaml.
# OAF_FIRSTRUN_PLATFORM_ROOT=release keeps the release's own root (all zeros today), which is how
# a run shows the assistant refused at its claim when nothing is installed.
PLATFORM_ROOT_MODE="${OAF_FIRSTRUN_PLATFORM_ROOT:-dev}"
case "$PLATFORM_ROOT_MODE" in dev|release) ;; *) fail "OAF_FIRSTRUN_PLATFORM_ROOT is dev or release, not '$PLATFORM_ROOT_MODE'" ;; esac
# OAF_FIRSTRUN_PLATFORM_ROOT_KEY_FILE: the per-run root's key from a file instead of made here, for
# the upgrade test only (scripts/upgrade_e2e.py, OpenAgenticFramework#607), which signs the next
# release's packages with the same root, as a real release root is kept across releases. The file
# is that run's, 0600 and this user's; it is mounted read-only into the one signing container and
# read there, never into a variable of this script, an argument or a log.
ROOT_KEY_ARGS=()
if [ -n "${OAF_FIRSTRUN_PLATFORM_ROOT_KEY_FILE:-}" ]; then
  [ "$PLATFORM_ROOT_MODE" = dev ] || fail "OAF_FIRSTRUN_PLATFORM_ROOT_KEY_FILE needs the per-run root"
  k=$OAF_FIRSTRUN_PLATFORM_ROOT_KEY_FILE
  { [ -f "$k" ] && [ ! -L "$k" ] && [ -O "$k" ] && [ "$(stat -c %a "$k")" = 600 ]; } \
    || fail "OAF_FIRSTRUN_PLATFORM_ROOT_KEY_FILE is not a regular 0600 file of this user"
  ROOT_KEY_ARGS=(-v "$k:/run/oaf-root/key.pem:ro")
fi
# The workflow box image for that root (glue#506): `build` or `skip`. By default it is built for a
# suite that runs workflows (phase 3, phase 4, the workflow chaos suite) and for a kept install a
# person uses, and never in CI, whose runners hold no key that reads oaf-box (set it to `build`
# there once one does). With the release's root there is nothing to build it for.
WF_MODE="${OAF_FIRSTRUN_WORKFLOW_BOX:-}"
if [ -z "$WF_MODE" ]; then
  WF_MODE=skip
  if [ "$PLATFORM_ROOT_MODE" = dev ] && [ -z "${CI:-}" ] && { [ -n "$P4_SETUP" ] || [ "$KEEP" = 1 ]; }; then
    WF_MODE=build
  fi
fi
case "$WF_MODE" in build|skip) ;; *) fail "OAF_FIRSTRUN_WORKFLOW_BOX is build or skip, not '$WF_MODE'" ;; esac
[ "$WF_MODE" = build ] && [ "$PLATFORM_ROOT_MODE" = release ] \
  && fail "OAF_FIRSTRUN_WORKFLOW_BOX=build needs the per-run root; with OAF_FIRSTRUN_PLATFORM_ROOT=release there is no key to build the workflow box image for"
if [ "$PLATFORM_ROOT_MODE" = dev ]; then
  command -v docker >/dev/null || fail "docker not found (the per-run platform root is signed in a container)"
  PLATFORM_DIR=$(mktemp -d "${TMPDIR:-/tmp}/oaf-platform-root.XXXXXX") || fail "mktemp"
  mkdir "$PLATFORM_DIR/packages" || fail "mkdir"
  sign_image=$(python3 -I -c '
import sys
sys.path.insert(0, "scripts")
from gen_compose import load
print(load("release.yaml")["pieces"]["engines-minimal"]["image"])
') || fail "the release's engine image (it carries oaf-box's build tool)"
  pull_image "$sign_image" 600 || fail "pulling the engine image to sign with"
  # As this host's user, so the run can remove what it wrote; no network, nothing writable but the
  # output directory and a private /tmp.
  fp=$("$TO" 300 docker run --rm --network none --read-only --cap-drop ALL \
        --security-opt no-new-privileges:true --user "$(id -u):$(id -g)" \
        --tmpfs /tmp:rw,nosuid,nodev,size=64m -e HOME=/tmp \
        -v "$PLATFORM_DIR/packages:/out" "${ROOT_KEY_ARGS[@]}" --entrypoint sh "$sign_image" -c '
set -eu
if [ -f /run/oaf-root/key.pem ]; then
OAF_PLATFORM_ROOT_KEY=$(cat /run/oaf-root/key.pem)
else
OAF_PLATFORM_ROOT_KEY=$(python -c "
from cryptography.hazmat.primitives import serialization as s
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
k = Ed25519PrivateKey.generate()
print(k.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()).decode(), end=str())
")
fi
export OAF_PLATFORM_ROOT_KEY
fp=$(python -m oaf_box.builtin.build fingerprint)
python -m oaf_box.builtin.build release --out /out/builtin --arch x86_64 --root-fingerprint "$fp" >/dev/null
python -m oaf_box.builtin.build release --package assistant --out /out/assistant --arch x86_64 \
  --root-fingerprint "$fp" >/dev/null
unset OAF_PLATFORM_ROOT_KEY
python -m oaf_box.builtin.build verify --dir /out/builtin --root-fingerprint "$fp" >/dev/null
python -m oaf_box.builtin.build verify --package assistant --dir /out/assistant --root-fingerprint "$fp" >/dev/null
echo "$fp"
') || fail "signing the platform packages with the per-run root (its errors are above)"
  printf '%s' "$fp" | grep -qxE 'sha256:[0-9a-f]{64}' || fail "the per-run root's fingerprint is not sha256:<64 hex>"
  ls "$PLATFORM_DIR"/packages/builtin/*/package.oafx "$PLATFORM_DIR"/packages/assistant/*/package.oafx >/dev/null 2>&1 \
    || fail "the per-run root signed no oaf/builtin or no oaf/assistant mount"
  # Read by `migrate-api` (UID 10001) through a read-only bind mount.
  chmod 755 "$PLATFORM_DIR" && chmod -R a+rX "$PLATFORM_DIR/packages" || fail "permissions on the signed packages"
  # --- the workflow box image, for this root only (glue#506) ---
  # Every data, code and tool node runs in the workflow box, and its image carries oaf/builtin signed
  # by the platform root: oaf-box's release builds it from the package the real root signed, and
  # its entry point refuses any other root. No such release exists yet (glue#77), so a test install
  # builds its own here, from oaf-box's Dockerfile at the commit release.yaml pins for `box`, with
  # the oaf/builtin the container above signed. The key is not involved: the build reads only the
  # signed package and the public fingerprint. The image stays in this host's Docker under a local
  # name, `oaf-workflow-dev:<project>`; nothing is pushed. It is never the production image
  # (docs/operations/production-readiness.md).
  #
  # The orchestrator and the runner take the image only as `<name>@sha256:<digest>`, and a local
  # build has one only with Docker's containerd image store; without it this refuses rather than
  # run with no workflow box. oaf-box and oaf-kernel are public and fetched over https.
  WF_IMAGE=""
  if [ "$WF_MODE" = build ]; then
    command -v git >/dev/null || fail "git not found (the workflow box image is built from oaf-box's source)"
    box_pin=$(python3 -I -c '
import sys
sys.path.insert(0, "scripts")
from gen_compose import load
p = load("release.yaml")["pieces"]["box"]
print(p["commit"], p["version"], p["kernel"])
') || fail "reading the oaf-box commit release.yaml pins for \`box\`"
    read -r box_commit box_version box_kernel <<< "$box_pin"
    printf '%s' "$box_commit" | grep -qxE '[0-9a-f]{40}' || fail "release.yaml's \`box\` piece names no 40-hex commit"
    wf_repo="${OAF_FIRSTRUN_OAF_BOX_REPO:-https://github.com/OpenAgenticFramework/oaf-box.git}"
    wf_src="$PLATFORM_DIR/oaf-box"
    git init -q "$wf_src" \
      && "$TO" 300 git -C "$wf_src" fetch -q --depth 1 "$wf_repo" "$box_commit" \
      && git -C "$wf_src" -c advice.detachedHead=false checkout -q FETCH_HEAD \
      || fail "fetching oaf-box at $box_commit from $wf_repo (the workflow box image is built from it)"
    [ "$(git -C "$wf_src" rev-parse HEAD)" = "$box_commit" ] || fail "oaf-box's checkout is not at $box_commit"
    cp -R "$PLATFORM_DIR/packages/builtin" "$wf_src/firstrun-builtin" || fail "copying the signed oaf/builtin into the build"
    WF_TAG="oaf-workflow-dev:$PROJECT"
    # oaf-box's Dockerfile uses BuildKit RUN mounts, so the classic builder cannot build it: refuse
    # up front, by name, rather than in the build's log. A job-private
    # DOCKER_CONFIG hides the plugins of the user's own ~/.docker (chaos.yml links them in).
    docker buildx version >/dev/null 2>&1 \
      || fail "building the workflow box image needs docker buildx, and this Docker CLI has none (DOCKER_CONFIG=${DOCKER_CONFIG:-~/.docker}: is cli-plugins in it?); OAF_FIRSTRUN_WORKFLOW_BOX=skip runs without data, code and tool nodes"
    echo "first-run: building the workflow box image from oaf-box $box_commit for the per-run root (minutes)"
    DOCKER_BUILDKIT=1 "$TO" 1800 docker build -f "$wf_src/images/workflow/Dockerfile" \
      --build-arg PLATFORM_ROOT_FINGERPRINT="$fp" --build-arg BUILTIN_DIR=firstrun-builtin \
      --label "org.openagenticframework.firstrun-project=$PROJECT" \
      -t "$WF_TAG" "$wf_src" > "$PLATFORM_DIR/workflow-build.log" 2>&1 \
      || { tail -40 "$PLATFORM_DIR/workflow-build.log"; fail "building the workflow box image for the per-run root (the end of its log is above); OAF_FIRSTRUN_WORKFLOW_BOX=skip runs without data, code and tool nodes"; }
    rm -rf "$wf_src"
    wf_id=$(docker image inspect --format '{{.Id}}' "$WF_TAG") || fail "reading the workflow box image's digest"
    WF_IMAGE="oaf-workflow-dev@$wf_id"
    printf '%s' "$WF_IMAGE" | grep -qxE 'oaf-workflow-dev@sha256:[0-9a-f]{64}' || fail "the workflow box image's digest is not sha256:<64 hex>: $wf_id"
    docker image inspect "$WF_IMAGE" >/dev/null 2>&1 \
      || fail "this host's Docker cannot name the image it just built by digest ($WF_IMAGE); the orchestrator and the runner take a workflow image only that way, which a local build supports only with Docker's containerd image store. Enable it, or set OAF_FIRSTRUN_WORKFLOW_BOX=skip"
    [ "$(docker image inspect --format '{{index .Config.Labels "org.openagenticframework.platform-root-fingerprint"}}' "$WF_IMAGE")" = "$fp" ] \
      || fail "the workflow box image does not name the per-run root"
    # As the runner starts a box and as oaf-box's release asks it: it starts under this root.
    wf_out=$("$TO" 120 docker run --rm --read-only --cap-drop ALL --network none \
      --security-opt no-new-privileges:true --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m,mode=0700,uid=10001 \
      "$WF_IMAGE" oaf-box-diagnostic --self-test 2>/dev/null)
    [ "$wf_out" = ok ] || fail "the workflow box image does not start under the per-run root (its self-test said '$wf_out')"
  fi
  # This run's release: the repository's, with the per-run root named in it. The generator reads
  # engines.json from beside the manifest.
  sed "s/^platform_root_fingerprint: .*/platform_root_fingerprint: $fp/" release.yaml > "$PLATFORM_DIR/release.yaml" \
    && cp engines.json "$PLATFORM_DIR/engines.json" \
    && python3 -I scripts/gen_compose.py "$PLATFORM_DIR/release.yaml" > "$PLATFORM_DIR/compose.yaml" \
    || fail "generating this run's compose file from its release"
  # Nothing but the root may differ from the committed compose.yaml: every changed line is the
  # fingerprint, and it changed everywhere the release's root is written -- except `first-boot`'s
  # command, which says beside the setup link that the placeholder root installs no platform
  # package (OpenAgenticFramework#518) and so loses that note under a real root. Exactly those two
  # forms of that one line, so a different change to it still counts.
  changed=$(diff compose.yaml "$PLATFORM_DIR/compose.yaml" | grep -E '^[<>]' \
    | grep -vE "^[<>] +OAF_PLATFORM_ROOT_FINGERPRINT: " \
    | grep -vE '^< +command: \["sh", "-c", "oaf-admin first-boot \|\| exit \$\$\?; echo .first-boot: this release pins no platform root yet .*"\]$' \
    | grep -vcE '^> +command: \["oaf-admin", "first-boot"\]$')
  [ "$changed" = 0 ] || fail "this run's compose file differs from compose.yaml in more than the platform root"
  [ "$(grep -c "OAF_PLATFORM_ROOT_FINGERPRINT: $fp" "$PLATFORM_DIR/compose.yaml")" = "$(grep -c 'OAF_PLATFORM_ROOT_FINGERPRINT: ' compose.yaml)" ] \
    || fail "this run's compose file does not name the per-run root everywhere compose.yaml names one"
  if [ -n "$WF_IMAGE" ]; then
    # The same release with the built image as its `box-workflow` piece: added, or, once the release
    # pins one (signed by the real root, which this run's root cannot verify), its image replaced.
    # Then the compose file may differ from the one checked above only where that image goes.
    mv "$PLATFORM_DIR/compose.yaml" "$PLATFORM_DIR/compose.root.yaml" || fail "mv"
    wf_old=$(python3 -I -c '
import re, sys
sys.path.insert(0, "scripts")
from gen_compose import load
path, image, version, commit, kernel = sys.argv[1:]
text = open(path).read()
lines = text.splitlines(keepends=True)
start = next((i for i, l in enumerate(lines) if l.rstrip("\n") == "  box-workflow:"), None)
old = ""
if start is None:
    text += ("" if text.endswith("\n") else "\n") + (
        f"  box-workflow:\n    version: {version}\n    commit: {commit}\n"
        f"    image: {image}\n    kernel: {kernel}\n")
else:
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"( {0,2})\S", lines[i])), len(lines))
    hits = [i for i in range(start + 1, end) if lines[i].startswith("    image: ")]
    if len(hits) != 1:
        sys.exit("release.yaml has a box-workflow piece without exactly one image line")
    old = lines[hits[0]].split(": ", 1)[1].strip()
    lines[hits[0]] = f"    image: {image}\n"
    text = "".join(lines)
open(path, "w").write(text)
if load(path)["pieces"]["box-workflow"]["image"] != image:
    sys.exit("the box-workflow piece does not read back as the built image")
print(old)
' "$PLATFORM_DIR/release.yaml" "$WF_IMAGE" "$box_version" "$box_commit" "$box_kernel") \
      && python3 -I scripts/gen_compose.py "$PLATFORM_DIR/release.yaml" > "$PLATFORM_DIR/compose.yaml" \
      || fail "pinning the workflow box image in this run's release"
    # diff exits 1 on a difference and 2 when it could not compare; only 0 or 1 is an answer.
    wf_diff=$(diff "$PLATFORM_DIR/compose.root.yaml" "$PLATFORM_DIR/compose.yaml"); [ $? -le 1 ] \
      || fail "could not compare this run's compose files"
    # Nothing removed but the allowlist (and, if the release pinned one, the old image), and no image
    # added but the built one.
    removed=$(printf '%s\n' "$wf_diff" | grep -E '^<' | grep -v 'OAF_ALLOWED_BOX_IMAGES: ' \
      | { if [ -n "$wf_old" ]; then grep -vF "$wf_old"; else cat; fi; } | grep -c .)
    other=$(printf '%s\n' "$wf_diff" | grep -E '^>' | grep -v 'OAF_ALLOWED_BOX_IMAGES: ' | grep -F '@sha256:' \
      | grep -vF "$WF_IMAGE" | grep -c .)
    [ "$removed" = 0 ] && [ "$other" = 0 ] \
      || fail "pinning the workflow box image changed more of this run's compose file than where that image goes"
    [ "$(grep -cxF "      OAF_WORKFLOW_IMAGE: $WF_IMAGE" "$PLATFORM_DIR/compose.yaml")" = 2 ] \
      && [ "$(grep -cxF "    image: $WF_IMAGE" "$PLATFORM_DIR/compose.yaml")" = 1 ] \
      && grep -E '^ +OAF_ALLOWED_BOX_IMAGES: ' "$PLATFORM_DIR/compose.yaml" | grep -qF "\"$WF_IMAGE\"" \
      || fail "this run's compose file does not give the workflow box image to both orchestrator processes, the runner's allowlist and its one-shot"
    echo "first-run: workflow box image $WF_IMAGE (oaf-box ${box_commit:0:7}, built for the per-run root; local only)"
  fi
  export OAF_E2E_PLATFORM_PACKAGES="$PLATFORM_DIR/packages"
  files=(--project-directory "$PWD" -f "$PLATFORM_DIR/compose.yaml" "${files[@]:2}" -f tests/fixtures/platform-root/compose.yaml)
  echo "first-run: per-run platform root $fp (oaf/builtin and oaf/assistant signed with it)"
fi

pick_ports() {
  local want_api="${OAF_API_PORT:-}" want_ui="${OAF_UI_PORT:-}"
  # A fourth port, for the model stub, a fifth, for the diag-sink, and a sixth, for the
  # inbound-email listener (`triggers-smtp`, published on OAF_BIND_ADDR like the api's), whichever
  # suite runs: unused by the suites that do not start them, and picking them in the same process is
  # what keeps them distinct. The three compose publishes are picked on the address they will be
  # published on: a port free on loopback can be held on another address, and the wildcard publish
  # would then fail.
  read -r OAF_API_PORT OAF_UI_PORT OAF_FIRSTRUN_STUB_PORT OAF_SLICE_STUB_PORT OAF_DIAG_SINK_PORT OAF_SMTP_PORT < <(python3 -I -c '
import socket, sys
a, b, c, d, e, f = (socket.socket() for _ in range(6))
a.bind((sys.argv[2], 0)); b.bind((sys.argv[2], 0))
for s in (c, d, e):
    s.bind((sys.argv[1], 0))
f.bind((sys.argv[2], 0))
print(*(s.getsockname()[1] for s in (a, b, c, d, e, f)))
' "$STUB_ADDR" "$OAF_BIND_ADDR") || fail "could not pick free ports"
  [ -n "${OAF_SMTP_PORT:-}" ] || fail "could not pick free ports"
  # A kept stack takes the ports it was given, so the tunnel to it can be written in advance.
  if [ "$KEEP" = 1 ]; then
    [ -n "$want_api" ] && OAF_API_PORT=$want_api
    [ -n "$want_ui" ] && OAF_UI_PORT=$want_ui
  fi
  export OAF_API_PORT OAF_UI_PORT OAF_FIRSTRUN_STUB_PORT OAF_SLICE_STUB_PORT OAF_DIAG_SINK_PORT OAF_SMTP_PORT
  # Here, because the addresses carry the ports, which a retry picks again. Unset, the compose
  # file's own localhost defaults apply (#181).
  if [ -n "${PUBLIC_HOST:-}" ]; then
    export OAF_UI_ORIGIN="http://${PUBLIC_HOST}:${OAF_UI_PORT}"
    export OAF_ALLOWED_ORIGINS="[\"$OAF_UI_ORIGIN\"]"
    export OAF_API_BASE_URL="http://${PUBLIC_HOST}:${OAF_API_PORT}"
    export OAF_API_PUBLIC_ORIGIN="$OAF_API_BASE_URL"
  fi
}
# Publish where a clean install does: compose's own default, the wildcard address (glue#756). The
# isolation check (setup step 6) probes the host at the runner's gateway on the UI port (#726), and a
# port published on host loopback is refused there (#729) -- so a loopback bind here stopped every
# suite built on this script at step 6, under a test named for a clean install with no hand edits.
# The probe port is deliberately left to the install's default, so a broken default fails here too.
export OAF_BIND_ADDR=0.0.0.0
pick_ports
# Free subnets too: the generator pins the networks inside 172.28.0.0/16 (rulings RA2 and RA3), and
# the smoke job may hold the defaults on this same host.
# shellcheck source=scripts/lib/subnets.sh
. "$(dirname "$0")/lib/subnets.sh"
pick_subnets || fail "could not pick free subnets inside 172.28.0.0/16"
echo "first-run: subnets internal=$OAF_INTERNAL_SUBNET edge=$OAF_EDGE_SUBNET runner=$OAF_RUNNER_ADDRESS"

# --- where the GitHub stub listens, and why not here ----------------------------------------
# **Its own per-project address, not the host's one** (OpenAgenticFramework#419). The other stubs
# above share the host's private address because each takes a port this script picks; the GitHub
# stub cannot, because a `github_token` connection's routes are fixed URLs with no port
# (`https://api.github.com`), so its TLS port is 443 and **443 is one per address**. Sharing the
# host's address therefore made it one stub per machine: two stacks collided with
# `Bind for <addr>:443 failed: port is already allocated`, three times over, and so did a by-hand
# run against CI's own E2E jobs -- a red check that said nothing about the diff.
#
# So it binds the gateway of its own bridge, which `lib/subnets.sh` picks per project from outside
# 172.28.0.0/16. That range matters: the egress check refuses the installation's own networks as
# class 1, which **no allowlist entry lifts**, while a private address outside them is class 2 and
# is admitted by the entry these suites already add. An explicit value still wins, so the old
# behaviour is one variable away.
OAF_SLICE2_GITHUB_ADDR="${OAF_SLICE2_GITHUB_ADDR:-${OAF_SLICE2_GITHUB_GATEWAY:-}}"
[ -n "$OAF_SLICE2_GITHUB_ADDR" ] || fail "no address for the GitHub stub: lib/subnets.sh exports OAF_SLICE2_GITHUB_GATEWAY"
python3 -I -c '
import ipaddress, sys
a = ipaddress.ip_address(sys.argv[1])
private = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
platform = [ipaddress.ip_network(n) for n in ("172.28.0.0/16", "172.30.0.0/16")]
if not any(a in n for n in private):
    sys.exit(f"{a} is not an RFC 1918 address; the egress allowlist admits only private targets")
if any(a in n for n in platform):
    sys.exit(f"{a} is inside a platform network (ruling RA2); the allowlist refuses it by design")
' "$OAF_SLICE2_GITHUB_ADDR" || fail "GitHub stub address"
export OAF_SLICE2_GITHUB_ADDR

# The feed stub (phase 3 only, tests/fixtures/feed-stub/): the RSS digest sample agent reads
# https://feeds.example.org/news.xml through the broker's credential-free route, which is https on
# 443 with no port of its own. 443 on the GitHub stub's gateway is taken, so the feed stub has a
# bridge of its own, picked by lib/subnets.sh the same way and for the same reason (#76).
if [ "$SUITE" = phase3 ]; then
  OAF_P3_FEED_ADDR="${OAF_P3_FEED_ADDR:-${OAF_P3_FEED_GATEWAY:-}}"
  [ -n "$OAF_P3_FEED_ADDR" ] || fail "no address for the feed stub: lib/subnets.sh exports OAF_P3_FEED_GATEWAY"
  [ -n "${OAF_P3_FEED_STUB_SUBNET:-}" ] || fail "no subnet for the feed stub: lib/subnets.sh exports OAF_P3_FEED_STUB_SUBNET"
  python3 -I -c '
import ipaddress, sys
a, gh = ipaddress.ip_address(sys.argv[1]), ipaddress.ip_address(sys.argv[2])
private = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
platform = [ipaddress.ip_network(n) for n in ("172.28.0.0/16", "172.30.0.0/16")]
if not any(a in n for n in private):
    sys.exit(f"{a} is not an RFC 1918 address; the egress allowlist admits only private targets")
if any(a in n for n in platform):
    sys.exit(f"{a} is inside a platform network (ruling RA2); the allowlist refuses it by design")
if a == gh:
    sys.exit(f"{a} is the GitHub stub address, whose 443 that stub already holds")
' "$OAF_P3_FEED_ADDR" "$OAF_SLICE2_GITHUB_ADDR" || fail "feed stub address"
  export OAF_P3_FEED_ADDR OAF_P3_FEED_STUB_SUBNET
fi

if [ -n "$GITHUB_STUB" ]; then
  # A CA that exists for this run only, and one certificate it signs for the names the connection's
  # routes use and for the stub's address (the test reads the stub's counters by address). The
  # files are world-readable because the stub (UID 10001) and the broker read them from a bind
  # mount; nothing here protects anything but this run, and the directory is removed with it.
  t="$OAF_SLICE2_TLS_DIR"
  openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=oaf repo slice test CA" \
    -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign" \
    -keyout "$t/ca.key" -out "$t/ca.pem" >/dev/null 2>&1 || fail "making the test CA"
  openssl req -newkey rsa:2048 -nodes -subj "/CN=github-stub" -keyout "$t/stub.key" -out "$t/stub.csr" >/dev/null 2>&1 \
    || fail "making the stub's key"
  # The IP SAN is the stub's **own** address, which is per project (#419): the suite reads
  # the stub's counters by address, so a certificate naming the provider stub's address
  # would fail that read while the broker's by-name connection still worked.
  printf 'subjectAltName=DNS:api.github.com,DNS:github.com,IP:%s\nextendedKeyUsage=serverAuth\n' "$OAF_SLICE2_GITHUB_ADDR" > "$t/ext"
  openssl x509 -req -in "$t/stub.csr" -CA "$t/ca.pem" -CAkey "$t/ca.key" -CAcreateserial -days 1 \
    -extfile "$t/ext" -out "$t/stub.pem" >/dev/null 2>&1 || fail "signing the stub's certificate"
  # Phase 3 also serves a user's own MCP server (tests/fixtures/mcp-stub/), published on the same
  # per-project address on its own port. Signed here, by the same CA, because the CA key is removed
  # on the next line and the runner and the broker already trust this CA: the MCP URL is
  # `https://<address>:<port>/mcp`, so the certificate carries the address and no name.
  if [ "$SUITE" = phase3 ]; then
    openssl req -newkey rsa:2048 -nodes -subj "/CN=mcp-stub" -keyout "$t/mcp-stub.key" -out "$t/mcp-stub.csr" >/dev/null 2>&1 \
      || fail "making the MCP stub's key"
    printf 'subjectAltName=IP:%s\nextendedKeyUsage=serverAuth\n' "$OAF_SLICE2_GITHUB_ADDR" > "$t/mcp-ext"
    openssl x509 -req -in "$t/mcp-stub.csr" -CA "$t/ca.pem" -CAkey "$t/ca.key" -CAcreateserial -days 1 \
      -extfile "$t/mcp-ext" -out "$t/mcp-stub.pem" >/dev/null 2>&1 || fail "signing the MCP stub's certificate"
    rm -f "$t/mcp-stub.csr" "$t/mcp-ext"
    # And the feed stub (tests/fixtures/feed-stub/), by the same CA, which the broker trusts
    # through the GitHub stub's overlay: the broker verifies it against `feeds.example.org`, the
    # name the agent's allowed host and the route carry; the IP SAN lets a probe read it by address.
    openssl req -newkey rsa:2048 -nodes -subj "/CN=feed-stub" -keyout "$t/feed-stub.key" -out "$t/feed-stub.csr" >/dev/null 2>&1 \
      || fail "making the feed stub's key"
    printf 'subjectAltName=DNS:feeds.example.org,IP:%s\nextendedKeyUsage=serverAuth\n' "$OAF_P3_FEED_ADDR" > "$t/feed-ext"
    openssl x509 -req -in "$t/feed-stub.csr" -CA "$t/ca.pem" -CAkey "$t/ca.key" -CAcreateserial -days 1 \
      -extfile "$t/feed-ext" -out "$t/feed-stub.pem" >/dev/null 2>&1 || fail "signing the feed stub's certificate"
    rm -f "$t/feed-stub.csr" "$t/feed-ext"
  fi
  rm -f "$t/ca.key" "$t/stub.csr" "$t/ext" "$t/ca.srl"
  chmod 755 "$SLICE2_DIR" "$t" && chmod 644 "$t"/* || fail "permissions on the test CA"
  echo "first-run: GitHub stub on $OAF_SLICE2_GITHUB_ADDR:443 (api.github.com and github.com inside the broker)"
fi

# Built here and not 140 lines earlier: it concatenates the GitHub stub's CA, and #419 moved that
# certificate after the subnet pick (the stub's address is now per project, and the certificate
# carries it as an IP SAN). Built before it, the `cat` has nothing to read and the install fails
# with "the phase 3 CA bundle" -- which is what #419 did to `phase3` mode, unseen because no CI job
# runs that suite (#290).
if [ "$SUITE" = phase3 ]; then
  # The runner's trust for the phase 3 exit (tests/fixtures/phase3/compose.yaml): both test CAs in
  # one bundle, since the runner's egress proxy makes the connection test's fetch and
  # SSL_CERT_FILE names one file. Certificates only, no key; it goes with the GitHub stub's
  # directory.
  mkdir -p "$SLICE2_DIR/p3-tls" || fail "mkdir"
  cat "$OAF_P4_MM_TLS_DIR/ca.pem" "$OAF_SLICE2_TLS_DIR/ca.pem" > "$SLICE2_DIR/p3-tls/ca.pem" \
    || fail "the phase 3 CA bundle"
  chmod 755 "$SLICE2_DIR/p3-tls" && chmod 644 "$SLICE2_DIR/p3-tls/ca.pem" || fail "permissions on the phase 3 CA bundle"
  export OAF_P3_TLS_DIR="$SLICE2_DIR/p3-tls"
fi

# The browser image is large (about 2 GB); pulled up front under its own bound, so a slow first
# pull is reported as itself and does not eat the browser test's time.
pull_image "$PLAYWRIGHT_IMAGE" 900 || fail "pulling $PLAYWRIGHT_IMAGE"

# --- up -------------------------------------------------------------------------------------
# `-d` deliberately (#262). This loop answers "did the stack get created, or did this host take the
# ports and subnets underneath us", which is what the clash grep below retries on; `--wait` would
# report an unhealthy service through that same path and tear the evidence down on the retry. What
# it does NOT answer is whether `up` returns 0 for the right reason: it returns 0 once the
# containers exist, so a one-shot nothing waits for passes it. That question is answered once per
# build by the second up in scripts/smoke.sh, which runs `--wait` -- and it is a property of the
# generated compose.yaml, which is the same file here, so it does not need asking twice on the
# slower of the two jobs.
P3_START=$SECONDS
attempt=0
while :; do
  attempt=$((attempt + 1))
  up_out=$("$TO" "$UP_TIMEOUT_S" docker compose -p "$PROJECT" "${files[@]}" up -d 2>&1) && { echo "$up_out" | tail -5; break; }
  echo "$up_out" | tail -20
  if [ "$attempt" -lt "$UP_ATTEMPTS" ] \
     && echo "$up_out" | grep -qiE 'port is already allocated|address already in use|pool overlaps|overlaps with other'; then
    echo "port or subnet clash on attempt $attempt; retrying with new ones"
    "$TO" "$DOWN_TIMEOUT_S" docker compose -p "$PROJECT" "${files[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
    pick_ports
    pick_subnets || fail "could not pick free subnets inside 172.28.0.0/16"
    continue
  fi
  logs_safe | tail -100
  fail "docker compose up (attempt $attempt)"
done
UI_URL="http://${PUBLIC_HOST:-localhost}:${OAF_UI_PORT}"
# `migrate-api` has finished (every service after it waits on it): its platform install lines,
# one per package (OpenAgenticFramework#403). With the per-run root both packages must have been
# verified and stored; with the release's all-zeros root, nothing.
platform_lines=$(dc logs --no-color migrate-api 2>&1 | grep -E 'platform install: ' | sed 's/^[^|]*| //')
[ -n "$platform_lines" ] && printf '%s\n' "$platform_lines" | sed 's/^/first-run: /'
if [ "$PLATFORM_ROOT_MODE" = dev ]; then
  for pkg in oaf/builtin oaf/assistant; do
    printf '%s\n' "$platform_lines" | grep -qE "platform install: $pkg .*\((already )?stored\)" \
      || { logs_safe | tail -60; fail "migrate-api did not install $pkg from the per-run platform root"; }
  done
fi
API_URL="http://${PUBLIC_HOST:-localhost}:${OAF_API_PORT}"
STUB_URL="http://${STUB_ADDR}:${OAF_FIRSTRUN_STUB_PORT}"
LLM_URL="http://${STUB_ADDR}:${OAF_SLICE_STUB_PORT}"
SINK_URL="http://${STUB_ADDR}:${OAF_DIAG_SINK_PORT}"
# The mail catcher (compose.stub.yaml, oaf-api#349): its message API on 127.0.0.1, and its SMTP
# port on the host's private address, both picked by Docker; e2e/first_run/mail.py uses them.
MAIL_ADDR=$(dc port mail-catcher 8025 2>/dev/null | head -n 1) || MAIL_ADDR=""
MAIL_SMTP=$(dc port mail-catcher 1025 2>/dev/null | head -n 1) || MAIL_SMTP=""
[ -n "$MAIL_ADDR" ] && [ -n "$MAIL_SMTP" ] || fail "the mail catcher published no port"
MAIL_URL="http://${MAIL_ADDR}"
MM_URL=""
if [ -n "$P4_SETUP" ]; then
  mm=$(dc port mattermost-stub 8443 2>/dev/null | head -n 1) || mm=""
  [ -n "$mm" ] || fail "the Mattermost stub published no port"
  MM_URL="https://${mm}"
fi

start=$SECONDS i=0 ready=""
while [ "$i" -lt "$MAX_ITER" ] && [ $((SECONDS - start)) -lt "$DEADLINE_S" ]; do
  i=$((i + 1))
  h=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://127.0.0.1:${OAF_API_PORT}/readyz" 2>/dev/null)
  c=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://127.0.0.1:${OAF_UI_PORT}/config.json" 2>/dev/null)
  s=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "${STUB_URL}/api/tags" 2>/dev/null)
  # The model stub's counter needs no key, so it answers 200 as soon as the stub listens.
  m=200
  case "$SUITE" in agent_slice|repo_slice|factory|exit_phase1|phase4|workflow_chaos|phase3) m=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "${LLM_URL}/stub/requests" 2>/dev/null) ;; esac
  # The diag-sink's counter, likewise keyless (the diagnostic and chaos suites).
  case "$SUITE" in diagnostic|chaos) m=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "${SINK_URL}/sink/requests" 2>/dev/null) ;; esac
  g=200
  [ -n "$MM_URL" ] && g=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 --cacert "$OAF_P4_MM_TLS_DIR/ca.pem" \
    -H @<(printf 'Authorization: Bearer %s\n' "$OAF_P4_MM_TOKEN") "${MM_URL}/stub/posts" 2>/dev/null)
  [ -n "$GITHUB_STUB" ] && g=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 \
    --cacert "$OAF_SLICE2_TLS_DIR/ca.pem" "https://${OAF_SLICE2_GITHUB_ADDR}/stub/requests" 2>/dev/null)
  if [ "$h" = 200 ] && [ "$c" = 200 ] && [ "$s" = 200 ] && [ "$m" = 200 ] && [ "$g" = 200 ]; then ready=yes; break; fi
  sleep 2
done
if [ -z "$ready" ]; then
  dc ps -a 2>&1; logs_safe | tail -200
  fail "stack not ready after ${i} polls: readyz=$h config.json=$c stub=$s model-stub=$m github-stub=${g:-}"
fi
echo "first-run: ok stack ready (readyz, config.json, provider stub after ${i} polls)"

# --- the setup link -------------------------------------------------------------------------
services=$(dc config --services 2>&1) || fail "listing services: $services"
printf '%s\n' "$services" | grep -qx first-boot \
  || fail "this release runs no first-boot service, so no setup link is printed (release.yaml must name entry point firstboot on an api image that ships oaf-admin; glue#212)"

# Bounded wait for first-boot to finish: it prints the link once, then exits.
start=$SECONDS i=0 state=""
while [ "$i" -lt "$MAX_ITER" ] && [ $((SECONDS - start)) -lt "$DEADLINE_S" ]; do
  i=$((i + 1))
  state=$(dc ps -a --format '{{.State}} {{.ExitCode}}' first-boot 2>/dev/null | head -1)
  case "$state" in exited*) break ;; esac
  sleep 2
done
[ "$state" = "exited 0" ] || { logs_safe | tail -100; fail "first-boot did not exit 0 (state: '${state:-none}')"; }

# One read, parsed and checked before the browser starts: exactly one link or a failure.
dc logs --no-color --no-log-prefix first-boot 2>/dev/null | python3 -I scripts/first_run_link.py >/dev/null \
  || fail "the setup link in first-boot's log"

# --- what a kept stack leaves behind --------------------------------------------------------
# Only with OAF_FIRSTRUN_KEEP=1. The directory is the user's own, 0700, and the browser container
# (which runs as this user) writes the admin's sign-in into it as a 0600 file. The setup link is
# never written: setup is finished by the time anybody reads this.
keep_args=()
if [ "$KEEP" = 1 ]; then
  mkdir -p "$KEEP_DIR" && chmod 700 "$KEEP_DIR" || fail "creating $KEEP_DIR"
  keep_args=(-v "$KEEP_DIR:/keep" -e OAF_FIRSTRUN_KEEP_DIR=/keep)
  {
    echo "# Settings of the kept stack $PROJECT, for later compose commands: source this file."
    echo "# NOT sufficient for a \`docker compose\` command over the suite's overlays: those"
    echo "# reference more variables than this carries, and compose interpolates every one of"
    echo "# them. Tearing the stack down needs none of it -- see teardown.sh (glue#432)."
    for v in OAF_API_PORT OAF_UI_PORT OAF_FIRSTRUN_STUB_ADDR OAF_FIRSTRUN_STUB_PORT \
             OAF_SLICE_STUB_ADDR OAF_SLICE_STUB_PORT OAF_INTERNAL_SUBNET OAF_INTERNAL_IP_RANGE OAF_EDGE_SUBNET \
             OAF_RUNNER_ADDRESS OAF_BROKER_ADDRESS OAF_BIND_ADDR; do
      printf 'export %s=%q\n' "$v" "${!v:-}"
    done
    # Without these a later compose command would put the services back on localhost. Single quotes,
    # not %q: the readers of this file only strip quotes, and the values hold none of their own.
    if [ -n "$PUBLIC_HOST" ]; then
      for v in OAF_UI_ORIGIN OAF_ALLOWED_ORIGINS OAF_API_BASE_URL OAF_API_PUBLIC_ORIGIN; do
        printf "export %s='%s'\n" "$v" "${!v}"
      done
    fi
  } > "$KEEP_DIR/stack.env"
  # The compose file arguments of this stack, one per line, for a later check that needs `docker
  # compose` over the same overlays (tests/exit/phase4.sh's exit lines on a kept install).
  printf '%s\n' "${files[@]}" > "$KEEP_DIR/compose.args"
  # teardown.sh is NOT written here: it is written before the stack comes up, so a run that
  # fails before this point still leaves one. stack.env stays, because it describes a stack
  # that is now actually up.
fi

# --- the box probe (repo slice) -------------------------------------------------------------
# On this host, beside the browser container, for the checks that need the container engine. It
# answers the test through the exchange directory and stops when cleanup writes `stop`.
slice2_args=()
if [ -n "$GITHUB_STUB" ]; then
  chmod 777 "$SLICE2_DIR/xchg" || fail "the probe's exchange directory"
  # The secrets the install was configured with, so the probe looks for those; in its environment,
  # never on its command line.
  OAF_SLICE2_GITHUB_TOKEN="${OAF_SLICE2_GITHUB_TOKEN:-ghp-PLANTED-slice2}" OAF_SLICE_STUB_KEY="${OAF_SLICE_STUB_KEY:-sk-PLANTED-slice}" \
  OAF_FACTORY_DRIVER_TOKEN="$OAF_FACTORY_DRIVER_TOKEN" \
  python3 -I e2e/repo_slice/box_probe.py --xchg "$SLICE2_DIR/xchg" --project "$PROJECT" \
    --engine-image "$OAF_SLICE2_GITHUB_STUB_IMAGE" --deadline-s "$BROWSER_TIMEOUT_S" &
  PROBE_PID=$!
  slice2_args=(-e OAF_SLICE2_GITHUB_ADDR="$OAF_SLICE2_GITHUB_ADDR" -e OAF_SLICE2_PROBE_DIR=/xchg
               -e OAF_SLICE2_CA_FILE=/tls/ca.pem
               -v "$SLICE2_DIR/xchg:/xchg" -v "$OAF_SLICE2_TLS_DIR/ca.pem:/tls/ca.pem:ro"
               -v "$PWD/e2e/repo_slice:/e2e-repo:ro")
  # The factory E2E runs the driver from the repository's own factory/driver, read-only, and
  # gives it its token in the environment the test hands the driver's settings file.
  [ "$SUITE" = factory ] && slice2_args+=(
                                          -v "$PWD/e2e/factory:/e2e-factory:ro"
                                          -v "$PWD/factory:/driver-root/factory:ro")
fi

# --- the database fixture (exit run) --------------------------------------------------------
exit_args=()
if [ -n "$EXIT_DIR" ]; then
  python3 -I e2e/exit_phase1/db_fixture.py --xchg "$EXIT_DIR" --project "$PROJECT" --deadline-s "$BROWSER_TIMEOUT_S" &
  FIXTURE_PID=$!
  exit_args=(-e OAF_EXIT_FIXTURE_DIR=/xchg -v "$EXIT_DIR:/xchg")
fi

# --- the packages fixture -------------------------------------------------------------------
pkg_args=()
if [ -n "$PKG_DIR" ]; then
  python3 -I e2e/packages/pkg_fixture.py --xchg "$PKG_DIR" --project "$PROJECT" \
    --api-image "$OAF_PACKAGES_API_IMAGE" --deadline-s "$BROWSER_TIMEOUT_S" &
  PKG_PID=$!
  pkg_args=(-e OAF_PACKAGES_FIXTURE_DIR=/xchg -v "$PKG_DIR:/xchg" -v "$PWD/e2e/packages:/e2e-packages:ro")
fi

# --- the chaos suite's handoff -------------------------------------------------------------
chaos_args=()
[ -n "$CHAOS_DIR" ] && chaos_args=(-e OAF_CHAOS_HANDOFF_DIR=/handoff -v "$CHAOS_DIR/handoff:/handoff"
                                   -v "$PWD/e2e/chaos:/e2e-chaos:ro")
p4_args=()
[ -n "$P4_DIR" ] && p4_args=(-e OAF_P4_HANDOFF_DIR=/handoff -v "$P4_DIR/handoff:/handoff"
                             -v "$PWD/e2e/phase4:/e2e-phase4:ro"
                             -e OAF_P4_MM_URL="$MM_URL" -e OAF_P4_MM_CA=/tls-mm/ca.pem
                             -v "$OAF_P4_MM_TLS_DIR/ca.pem:/tls-mm/ca.pem:ro")

# --- the browser's keys ---------------------------------------------------------------------
# The planted keys and tokens the browser test uses go in through an env file, never on docker's
# command line, where every process on the host can read them. The file is the user's own, 0600, in
# a 0700 directory, and cleanup removes it on every exit path.
SECRETS_DIR=$(mktemp -d "${TMPDIR:-/tmp}/oaf-firstrun-env.XXXXXX") || fail "mktemp"
chmod 700 "$SECRETS_DIR" || fail "chmod on the env file's directory"
SECRETS_ENV="$SECRETS_DIR/browser.env"
# The redirection is inside the subshell, so the file is created under its umask.
( umask 077
  { printf 'OAF_SLICE_STUB_KEY=%s\n' "${OAF_SLICE_STUB_KEY:-sk-PLANTED-slice}"
    printf 'OAF_DIAG_SINK_KEY=%s\n' "${OAF_DIAG_SINK_KEY:-sk-PLANTED-diag}"
    [ -n "$P4_SETUP" ] && printf 'OAF_P4_MM_TOKEN=%s\n' "$OAF_P4_MM_TOKEN"
    if [ -n "$GITHUB_STUB" ]; then
      printf 'OAF_SLICE2_GITHUB_TOKEN=%s\n' "${OAF_SLICE2_GITHUB_TOKEN:-ghp-PLANTED-slice2}"
      [ "$SUITE" = factory ] && printf 'OAF_FACTORY_DRIVER_TOKEN=%s\n' "$OAF_FACTORY_DRIVER_TOKEN"
    fi
    true; } > "$SECRETS_ENV" ) || fail "writing the browser's env file"
[ "$(stat -c %a "$SECRETS_ENV" 2>/dev/null || stat -f %Lp "$SECRETS_ENV")" = 600 ] || fail "the browser's env file is not 0600"

# --- the browser ----------------------------------------------------------------------------
# The same read again, piped straight into the test's stdin. `--network host` so the browser
# reaches the UI and API at 127.0.0.1, or at OAF_FIRSTRUN_PUBLIC_HOST (they are published on every
# address, loopback included), at the origin the API allows.
#
# On the host's network Chromium also sees every interface Docker adds or removes for other installs,
# and drops the requests it has waiting with ERR_NETWORK_CHANGED: the page stays blank, or a call
# fails (OpenAgenticFramework#137). BROWSER_SECURITY denies the browser container the netlink socket
# it learns that from. The profile replaces Docker's own, so the container also gives up every
# capability and cannot gain a privilege.
BROWSER_SECURITY=(--cap-drop ALL --security-opt no-new-privileges
                  --security-opt "seccomp=$PWD/e2e/first_run/no-network-events.seccomp.json")
echo "first-run: running the browser test"
dc logs --no-color --no-log-prefix first-boot 2>/dev/null \
  | python3 -I scripts/first_run_link.py \
  | "$TO" "$BROWSER_TIMEOUT_S" docker run --rm -i --name "${PROJECT}-browser" \
      --network host "${BROWSER_SECURITY[@]}" --user "$(id -u):$(id -g)" -e HOME=/tmp \
      -e OAF_FIRSTRUN_UI_URL="$UI_URL" -e OAF_FIRSTRUN_API_URL="$API_URL" -e OAF_FIRSTRUN_STUB_URL="$STUB_URL" \
      -e OAF_SLICE_LLM_URL="$LLM_URL" -e OAF_DIAG_SINK_URL="$SINK_URL" -e OAF_FIRSTRUN_MAIL_URL="$MAIL_URL" -e OAF_FIRSTRUN_MAIL_SMTP="$MAIL_SMTP" --env-file "$SECRETS_ENV" -e OAF_FIRSTRUN_SUITE="$SUITE" ${keep_args[@]+"${keep_args[@]}"} ${slice2_args[@]+"${slice2_args[@]}"} ${exit_args[@]+"${exit_args[@]}"} ${pkg_args[@]+"${pkg_args[@]}"} ${chaos_args[@]+"${chaos_args[@]}"} ${p4_args[@]+"${p4_args[@]}"} \
      -v "$PWD/e2e/first_run:/e2e:ro" -v "$PWD/e2e/agent_slice:/e2e-slice:ro" -v "$PWD/e2e/exit_phase1:/e2e-exit:ro" \
      -v "$PWD/e2e/diagnostic:/e2e-diag:ro" -w /tmp \
      "$PLAYWRIGHT_IMAGE" sh -c 'set -e
        python3 -m pip install -q --no-cache-dir --disable-pip-version-check --require-hashes \
          --only-binary :all: --target /tmp/pkgs -r /e2e/requirements.txt </dev/null >&2
        if [ "$OAF_FIRSTRUN_SUITE" = agent_slice ]; then exec python3 -I /e2e-slice/run.py; fi
        if [ "$OAF_FIRSTRUN_SUITE" = repo_slice ]; then exec python3 -I /e2e-repo/run.py; fi
        if [ "$OAF_FIRSTRUN_SUITE" = factory ]; then exec python3 -I /e2e-factory/run.py; fi
        if [ "$OAF_FIRSTRUN_SUITE" = exit_phase1 ]; then exec python3 -I /e2e-exit/run.py; fi
        if [ "$OAF_FIRSTRUN_SUITE" = packages ]; then exec python3 -I /e2e-packages/run.py; fi
        if [ "$OAF_FIRSTRUN_SUITE" = diagnostic ]; then exec python3 -I /e2e-diag/run.py; fi
        if [ "$OAF_FIRSTRUN_SUITE" = chaos ]; then exec python3 -I /e2e-chaos/run.py; fi
        if [ "$OAF_FIRSTRUN_SUITE" = phase4 ] || [ "$OAF_FIRSTRUN_SUITE" = workflow_chaos ] || [ "$OAF_FIRSTRUN_SUITE" = phase3 ]; then exec python3 -I /e2e-phase4/run.py; fi
        exec python3 -I /e2e/run.py'
rc=$?
if [ "$rc" -ne 0 ]; then
  echo "--- docker compose ps"; dc ps -a 2>&1
  echo "--- logs (redacted)"; logs_safe | tail -150
  killed_note "$rc"
  fail "$TEST_NAME (exit $rc)"
fi
if [ "$KEEP" = 1 ] && [ "$SUITE" = first_run ]; then
  # The browser test has removed its provider and allowlist entry (#28); these served only them.
  dc rm -sfv provider-stub mail-catcher >/dev/null 2>&1 \
    && docker network rm "${PROJECT}_provider-stub" >/dev/null 2>&1 \
    || echo "WARN: could not remove the check's stub containers and their network; teardown.sh will" >&2
  echo "first-run: open it at $UI_URL"
fi
echo "first-run: PASS $TEST_NAME"

# --- the chaos suite, on this host ----------------------------------------------------------
# After the browser, on the same install, while it is still up. pytest comes from a throwaway directory
# (hash-pinned wheels only); the suite reads the handoff once and deletes it.
if [ "$SUITE" = chaos ]; then
  [ -f "$CHAOS_DIR/handoff/handoff.json" ] || fail "the chaos setup wrote no handoff"
  # Into a directory of this run's, not a venv (a host need not have ensurepip); run with `-s`, so
  # no user-site pytest is picked up instead, and with that directory first on the path.
  "$TO" 300 python3 -m pip install -q --disable-pip-version-check --no-cache-dir --require-hashes \
    --only-binary :all: --target "$CHAOS_DIR/pkgs" -r tests/chaos/requirements.txt </dev/null \
    || fail "installing the chaos suite's pytest (needs python3 -m pip)"
  CHAOS_LOG="${OAF_CHAOS_LOG:-$CHAOS_DIR/chaos.log}"
  echo "first-run: running the chaos suite (scenarios: ${OAF_CHAOS_SCENARIOS:-all}; repeat ${OAF_CHAOS_REPEAT:-10}${OAF_CHAOS_PLANT:+; PLANTED ${OAF_CHAOS_PLANT}})"
  OAF_CHAOS_HANDOFF="$CHAOS_DIR/handoff/handoff.json" OAF_CHAOS_PROJECT="$PROJECT" \
  OAF_CHAOS_COMPOSE="$(printf '%s\n' "${files[@]}")" \
  OAF_CHAOS_API_URL="$API_URL" OAF_CHAOS_UI_URL="$UI_URL" OAF_CHAOS_SINK_URL="$SINK_URL" \
  PYTHONPATH="$CHAOS_DIR/pkgs" PYTHONDONTWRITEBYTECODE=1 \
    "$TO" "${OAF_CHAOS_TIMEOUT_S:-6600}" python3 -s -m pytest tests/chaos -v -s -rfE \
      -p no:cacheprovider --junitxml="$CHAOS_DIR/junit.xml" 2>&1 | tee "$CHAOS_LOG"
  rc=${PIPESTATUS[0]}
  if [ -n "${OAF_CHAOS_PLANT:-}" ]; then
    # The plant is a sitecustomize, and Python only warns when one fails to import: a plant that
    # never loaded is an unplanted orchestrator, whose clean run would read as "control not
    # caught" for the wrong reason (OpenAgenticFramework#516). Every orchestrator process must
    # have announced it.
    for s in orchestrator orchestrator-worker; do
      ids=$(docker ps -aq --filter "label=com.docker.compose.project=$PROJECT" \
              --filter "label=com.docker.compose.service=$s")
      [ -n "$ids" ] || fail "negative control ${OAF_CHAOS_PLANT}: no $s container to check the plant in"
      for id in $ids; do
        # grep reads the whole log (no -q): an early exit would fail `docker logs` on a closed pipe
        # under pipefail, and a plant that loaded would read as one that did not.
        docker logs "$id" 2>&1 | grep -F "chaos plant: ${OAF_CHAOS_PLANT} is ACTIVE" >/dev/null \
          || fail "negative control ${OAF_CHAOS_PLANT}: the plant never loaded in $s ${id:0:12}"
      done
    done
    echo "first-run: chaos plant ${OAF_CHAOS_PLANT} active in every orchestrator process"
    # A control passes only by failing for its own reason: pytest's "tests failed" (1), and the
    # kill-box scenario among the junit FAILURES (not errors) on a duplicated effect.
    [ "$rc" -eq 1 ] || fail "negative control ${OAF_CHAOS_PLANT}: the suite exited $rc, not 1 (tests failed)"
    python3 -I -c '
import sys, xml.etree.ElementTree as ET
for case in ET.parse(sys.argv[1]).iter("testcase"):
    f = case.find("failure")
    if case.get("name", "").startswith("test_chaos_kill_box_mid_step") and f is not None \
            and "CHAOS VIOLATION duplicate_effect" in (f.get("message", "") + (f.text or "")):
        sys.exit(0)
sys.exit(1)' "$CHAOS_DIR/junit.xml" || fail "negative control ${OAF_CHAOS_PLANT}: chaos_kill_box_mid_step did not fail on a duplicated effect"
    echo "first-run: PASS chaos negative control (${OAF_CHAOS_PLANT} caught as a duplicated effect)"
    exit 0
  fi
  if [ "$rc" -ne 0 ]; then
    echo "--- docker compose ps"; dc ps -a 2>&1
    # The services a run passes through, each on its own tail: the combined tail below is mostly
    # whichever service logs most.
    for s in orchestrator-worker orchestrator runner broker api; do
      echo "--- $s (last 60 lines, redacted)"
      dc logs --no-color --tail 60 "$s" 2>&1 | python3 -I scripts/first_run_link.py --redact
    done
    echo "--- logs (redacted)"; logs_safe | tail -150
    killed_note "$rc"
    fail "chaos suite (exit $rc)"
  fi
  echo "first-run: PASS chaos suite"
fi

# --- the phase 4 workflow suite, on this host ------------------------------------------------
# After the browser, on the same install, while it is still up; pytest as for the chaos suite.
if [ "$SUITE" = phase4 ]; then
  [ -f "$P4_DIR/handoff/handoff.json" ] || fail "the phase 4 setup wrote no handoff"
  "$TO" 300 python3 -m pip install -q --disable-pip-version-check --no-cache-dir --require-hashes \
    --only-binary :all: --target "$P4_DIR/pkgs" -r tests/chaos/requirements.txt </dev/null \
    || fail "installing the phase 4 suite's pytest (needs python3 -m pip)"
  P4_LOG="${OAF_P4_LOG:-$P4_DIR/phase4.log}"
  echo "first-run: running the phase 4 workflow suite"
  OAF_P4_HANDOFF="$P4_DIR/handoff/handoff.json" OAF_P4_PROJECT="$PROJECT" \
  OAF_P4_COMPOSE="$(printf '%s\n' "${files[@]}")" \
  OAF_P4_API_URL="$API_URL" OAF_P4_UI_URL="$UI_URL" OAF_P4_LLM_URL="$LLM_URL" \
  OAF_P4_MM_URL="$MM_URL" OAF_P4_MM_CA="$OAF_P4_MM_TLS_DIR/ca.pem" \
  OAF_P4_SMTP_ADDR="127.0.0.1:${OAF_SMTP_PORT}" \
  PYTHONPATH="$P4_DIR/pkgs" PYTHONDONTWRITEBYTECODE=1 \
    "$TO" "${OAF_P4_TIMEOUT_S:-1800}" python3 -s -m pytest tests/integration/test_phase4_workflows.py \
      -v -s -rfEs -p no:cacheprovider --junitxml="$P4_DIR/junit.xml" 2>&1 | tee "$P4_LOG"
  rc=${PIPESTATUS[0]}
  # The junit record, when asked for (tests/exit/phase4.sh reads one verdict per test from it).
  if [ -n "${OAF_P4_JUNIT:-}" ]; then
    cp "$P4_DIR/junit.xml" "$OAF_P4_JUNIT" 2>/dev/null || echo "first-run: WARN the suite wrote no junit record"
  fi
  if [ "$rc" -ne 0 ]; then
    echo "--- docker compose ps"; dc ps -a 2>&1
    for s in orchestrator-worker orchestrator triggers api-internal api runner broker; do
      echo "--- $s (last 60 lines, redacted)"
      dc logs --no-color --tail 60 "$s" 2>&1 | python3 -I scripts/first_run_link.py --redact
    done
    killed_note "$rc"
    fail "phase 4 workflow suite (exit $rc)"
  fi
  echo "first-run: PASS phase 4 workflow suite"
fi

# --- the phase 3 exit run, on this host ------------------------------------------------------
# After the browser, on the same install; pytest as for the phase 4 suite. The setup's duration
# (compose up to the handoff, no file edited) is exit check E1's scripted half.
if [ "$SUITE" = phase3 ]; then
  echo "first-run: phase 3 setup took $((SECONDS - P3_START))s from compose up to the handoff"
  [ -f "$P4_DIR/handoff/handoff.json" ] || fail "the phase 3 setup wrote no handoff"
  "$TO" 300 python3 -m pip install -q --disable-pip-version-check --no-cache-dir --require-hashes \
    --only-binary :all: --target "$P4_DIR/pkgs" -r tests/chaos/requirements.txt </dev/null \
    || fail "installing the phase 3 suite's pytest (needs python3 -m pip)"
  P3_LOG="${OAF_P3_LOG:-$P4_DIR/phase3.log}"
  # OAF_P3_CASES names checks to run instead of all of them, for reproducing one failure against a
  # kept stack without a 70-minute pass. A selection is NOT a gate: it cannot satisfy the exit
  # criteria, so the exit-line check is skipped -- and because skipping it is what makes a partial
  # run unmistakable for the gate, two of the three signals are machine-visible: a junit at
  # junit-partial.xml and an exit status of 75. The banners are the third, not the first. A subset
  # that prints a clean tail where a verdict belongs is how a partial run gets quoted as a pass.
  # A selection is NOT the exit gate, and the only defences that survive a reader who is not
  # looking are the ones a machine cannot miss: a **distinct non-zero exit status** and a junit
  # written somewhere the gate's consumers do not read. Banners on stdout are not enough -- pytest
  # still prints PASSED, the junit is still an ordinary green suite, and an exit-code check still
  # sees 0. A review round made exactly that point about the first version of this.
  p3_k=()
  P3_PARTIAL=0
  P3_JUNIT="$P4_DIR/junit.xml"
  if [ -n "${OAF_P3_CASES:-}" ]; then
    expr=""
    # Split on commas ONLY, with no globbing and no IFS surprises: an unquoted ${v//,/ } splits on
    # spaces and tabs too and expands glob characters against the working directory first.
    old_ifs="$IFS"; set -f; IFS=','
    # shellcheck disable=SC2206
    read -r -a p3_cases <<< "$OAF_P3_CASES"
    IFS="$old_ifs"; set +f
    for c in ${p3_cases[@]+"${p3_cases[@]}"}; do
      [ -z "$c" ] && continue
      # A Python identifier and nothing else. This refuses a regex metacharacter before it reaches
      # grep (where `.` or `.*` would match a different check's name), refuses a leading dash, and
      # refuses whitespace -- rather than reporting any of them as "unknown".
      case "$c" in
        *[!A-Za-z0-9_]* | "" | [0-9]*)
          fail "OAF_P3_CASES: '$c' is not a check name (letters, digits and underscores only)" ;;
      esac
      # Anchored, and requires the opening parenthesis, so a mention in a comment or a string
      # cannot validate a name that has no test.
      grep -qE "^def test_${c}\(" tests/integration/test_phase3_exit.py \
        || fail "OAF_P3_CASES names an unknown check 'test_${c}' (no such def in tests/integration/test_phase3_exit.py)"
      expr="${expr:+$expr or }test_$c"
    done
    # A value of only separators would otherwise reach pytest as -k "" and run EVERYTHING while
    # labelling the result partial, which is the worst of both.
    [ -n "$expr" ] || fail "OAF_P3_CASES is set but names no check: '$OAF_P3_CASES'"
    p3_k=(-k "$expr")
    P3_PARTIAL=1
    P3_JUNIT="$P4_DIR/junit-partial.xml"
    echo "first-run: ##### PARTIAL phase 3 run: only '$expr'. This is NOT the exit gate. #####"
  fi
  echo "first-run: running the phase 3 exit suite${OAF_P3_CASES:+ (PARTIAL: $OAF_P3_CASES)}"
  OAF_P4_HANDOFF="$P4_DIR/handoff/handoff.json" OAF_P4_PROJECT="$PROJECT" \
  OAF_P4_COMPOSE="$(printf '%s\n' "${files[@]}")" \
  OAF_P4_API_URL="$API_URL" OAF_P4_UI_URL="$UI_URL" OAF_P4_LLM_URL="$LLM_URL" \
  OAF_P4_MM_URL="$MM_URL" OAF_P4_MM_CA="$OAF_P4_MM_TLS_DIR/ca.pem" \
  OAF_P3_GITHUB_ADDR="$OAF_SLICE2_GITHUB_ADDR" OAF_P3_GITHUB_CA="$OAF_SLICE2_TLS_DIR/ca.pem" \
  OAF_P3_FEED_ADDR="$OAF_P3_FEED_ADDR" \
  PYTHONPATH="$P4_DIR/pkgs" PYTHONDONTWRITEBYTECODE=1 \
    "$TO" "${OAF_P3_TIMEOUT_S:-2400}" python3 -s -m pytest tests/integration/test_phase3_exit.py \
      ${p3_k[@]+"${p3_k[@]}"} \
      -v -s -rfEs -p no:cacheprovider --junitxml="$P3_JUNIT" 2>&1 | tee "$P3_LOG"
  rc=${PIPESTATUS[0]}
  if [ "$P3_PARTIAL" = 1 ]; then
    # The exit-line check below cannot pass on a subset, so it is skipped -- and skipping it is
    # exactly why this run must not be able to look like the gate. Three things say so, two of them
    # to a machine: the junit is at junit-partial.xml rather than junit.xml, and the status is 75
    # whatever pytest said. The per-test results are in the log and are the point of the run.
    echo "first-run: ##### PARTIAL run ('$OAF_P3_CASES'): the exit-line check is SKIPPED, the junit"
    echo "first-run: ##### is $P3_JUNIT, and this exits 75 even if the case passed. It proves one"
    echo "first-run: ##### case, never phase 3. pytest said: rc=$rc"
    [ "$rc" -ne 0 ] && echo "first-run: ##### and the case itself FAILED (pytest rc=$rc)"
    exit 75
  fi
  # One line per exit check, PASS, FAIL or NOT RUN (a NOT RUN is a failure: tests/exit/phase3.sh).
  python3 -I tests/exit/check_lines.py "$P3_JUNIT" || rc=1
  if [ "$rc" -ne 0 ]; then
    echo "--- docker compose ps"; dc ps -a 2>&1
    for s in orchestrator-worker orchestrator api-internal api runner broker; do
      echo "--- $s (last 60 lines, redacted)"
      dc logs --no-color --tail 60 "$s" 2>&1 | python3 -I scripts/first_run_link.py --redact
    done
    killed_note "$rc"
    fail "phase 3 exit suite (exit $rc)"
  fi
  echo "first-run: PASS phase 3 exit suite"
fi

# --- the workflow chaos suite, on this host --------------------------------------------------
# The phase 4 suite's handoff and environment, plus the model stub's address for its hold counter.
if [ "$SUITE" = workflow_chaos ]; then
  [ -f "$P4_DIR/handoff/handoff.json" ] || fail "the workflow chaos setup wrote no handoff"
  "$TO" 300 python3 -m pip install -q --disable-pip-version-check --no-cache-dir --require-hashes \
    --only-binary :all: --target "$P4_DIR/pkgs" -r tests/chaos/requirements.txt </dev/null \
    || fail "installing the workflow chaos suite's pytest (needs python3 -m pip)"
  # OAF_WF_CHAOS_CASES (comma list) as a -k expression of exact test names.
  wfc_k=()
  if [ -n "${OAF_WF_CHAOS_CASES:-}" ]; then
    expr=""
    for c in ${OAF_WF_CHAOS_CASES//,/ }; do
      case "$c" in
        wf_kill_orchestrator_mid_agent_step|wf_drop_database_connection_30s_mid_agent_step|wf_restart_platform_while_waiting_for_approval|wf_restart_platform_while_timer_due) ;;
        # Their step runs in the workflow box: named on purpose, they never skip for want of one.
        wf_kill_workflow_box_mid_artifact_reserve|wf_kill_workflow_box_mid_artifact_upload)
          [ -n "${WF_IMAGE:-}" ] || fail "OAF_WF_CHAOS_CASES names $c, whose step runs in the workflow box, and this install has none: set OAF_FIRSTRUN_WORKFLOW_BOX=build" ;;
        *) fail "OAF_WF_CHAOS_CASES names an unknown case '$c'" ;;
      esac
      expr="${expr:+$expr or }test_$c"
    done
    wfc_k=(-k "$expr")
  fi
  WFC_LOG="${OAF_WF_CHAOS_LOG:-$P4_DIR/workflow-chaos.log}"
  case "${OAF_WF_CHAOS_PLANT:-}" in
    "") ;;
    forget_write_key)
      [ -n "${OAF_WF_CHAOS_CASES:-}" ] || fail "OAF_WF_CHAOS_PLANT needs OAF_WF_CHAOS_CASES naming the artifact cases only"
      for c in ${OAF_WF_CHAOS_CASES//,/ }; do
        case "$c" in wf_kill_workflow_box_mid_artifact_*) ;; *) fail "OAF_WF_CHAOS_PLANT=forget_write_key plants nothing in $c" ;; esac
      done ;;
    *) fail "OAF_WF_CHAOS_PLANT is unset or forget_write_key, not '${OAF_WF_CHAOS_PLANT}'" ;;
  esac
  echo "first-run: running the workflow chaos suite (cases: ${OAF_WF_CHAOS_CASES:-all}; repeat ${OAF_WF_CHAOS_REPEAT:-20}${OAF_WF_CHAOS_PLANT:+; PLANTED ${OAF_WF_CHAOS_PLANT}})"
  OAF_P4_HANDOFF="$P4_DIR/handoff/handoff.json" OAF_P4_PROJECT="$PROJECT" \
  OAF_P4_COMPOSE="$(printf '%s\n' "${files[@]}")" \
  OAF_P4_API_URL="$API_URL" OAF_P4_UI_URL="$UI_URL" OAF_P4_LLM_URL="$LLM_URL" \
  OAF_P4_MM_URL="$MM_URL" OAF_P4_MM_CA="$OAF_P4_MM_TLS_DIR/ca.pem" OAF_P4_WORKFLOW_IMAGE="${WF_IMAGE:-}" \
  PYTHONPATH="$P4_DIR/pkgs" PYTHONDONTWRITEBYTECODE=1 \
    "$TO" "${OAF_WF_CHAOS_TIMEOUT_S:-6600}" python3 -s -m pytest tests/chaos/test_workflow_chaos.py \
      ${wfc_k[@]+"${wfc_k[@]}"} -v -s -rfEs -p no:cacheprovider --junitxml="$P4_DIR/junit.xml" 2>&1 | tee "$WFC_LOG"
  rc=${PIPESTATUS[0]}
  if [ -n "${OAF_WF_CHAOS_PLANT:-}" ]; then
    # A control passes only by failing for its own reason: pytest's "tests failed" (1), and exactly
    # one junit testcase per named case and repetition, none skipped or errored, every one a FAILURE
    # on a second file for the write key. A case that skipped or never ran is not a caught plant.
    [ "$rc" -eq 1 ] || fail "workflow chaos negative control ${OAF_WF_CHAOS_PLANT}: the suite exited $rc, not 1 (tests failed)"
    python3 -I -c '
import sys, xml.etree.ElementTree as ET
names, repeat = sys.argv[2].split(","), int(sys.argv[3])
want = sorted(f"test_{n}[rep{r:02d}]" for n in names for r in range(1, repeat + 1))
cases = list(ET.parse(sys.argv[1]).iter("testcase"))
got = sorted(c.get("name", "") for c in cases)
def caught(c):
    f = c.find("failure")
    return (f is not None and c.find("skipped") is None and c.find("error") is None
            and "CHAOS VIOLATION duplicate_effect" in f.get("message", "") + (f.text or ""))
n = sum(1 for c in cases if caught(c))
print(f"first-run: control caught {n} of {len(want)} repetition(s) ({len(cases)} testcase(s) recorded)")
sys.exit(0 if got == want and n == len(want) else 1)' "$P4_DIR/junit.xml" "$OAF_WF_CHAOS_CASES" "${OAF_WF_CHAOS_REPEAT:-20}" \
      || fail "workflow chaos negative control ${OAF_WF_CHAOS_PLANT}: not exactly every named case and repetition failed on a second file"
    echo "first-run: PASS workflow chaos negative control (${OAF_WF_CHAOS_PLANT} caught as a second file)"
  elif [ "$rc" -ne 0 ]; then
    echo "--- docker compose ps"; dc ps -a 2>&1
    for s in orchestrator-worker orchestrator triggers api-internal api runner broker; do
      echo "--- $s (last 60 lines, redacted)"
      dc logs --no-color --tail 60 "$s" 2>&1 | python3 -I scripts/first_run_link.py --redact
    done
    killed_note "$rc"
    fail "workflow chaos suite (exit $rc)"
  else
    echo "first-run: PASS workflow chaos suite"
  fi
fi
[ "$SUITE" = repo_slice ] && echo "first-run: agent opened a pull request"
[ "$SUITE" = factory ] && echo "first-run: a labelled issue got a pull request and a review"
[ "$SUITE" = diagnostic ] && echo "first-run: the diagnostic run succeeded, and so did a header-key webhook run"
exit 0
