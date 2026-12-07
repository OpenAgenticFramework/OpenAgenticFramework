#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# The positive control for the `--wait` in scripts/smoke.sh (OpenAgenticFramework#262).
#
# `scripts/smoke.sh`'s second `up` runs with `--wait`, which is what makes a one-shot nobody waits
# for a failure instead of a silent pass: `up -d` returns 0 whether or not the install is startable
# that way, so for as long as every call site used it, no check in this repository could see the
# defect of #259. That was found by oaf-api's install tests, in another repository.
#
# A check that has only ever been green proves nothing, so this asserts, on the host that is about
# to run the smoke, that `up --wait` here still distinguishes the two shapes:
#
#   dangling   a one-shot `restart: "no"` that nothing depends on   -> expected NON-ZERO, and
#                                                                       Compose must name it
#   waited     the same one-shot, with a service that waits for it  -> expected ZERO
#
# The two are raised ONE AT A TIME and the first is released before the second goes up, so in the
# ordinary case this holds a single extra network on the runner rather than two (glue#279: that
# host has run out of Docker subnets with three heavy compose jobs live). Not a guarantee: if that
# release fails it is reported as a WARN and the run continues, which is the old two-network shape
# -- so read the WARN rather than this sentence. The comparison is unaffected either way; it is
# between two exit codes, not between two running stacks.
#
# Both directions are asserted on purpose. Without the second, a Compose that failed *every* `up`
# would satisfy the first and read as a working control -- the vacuous-control fault this exists to
# avoid. Measured on Compose 2.40.3 when #259 was fixed and again on 5.3.1; the point of running
# it every build is that neither of those is a claim about the version CI has today.
set -u

fail() { echo "FAIL: $*"; exit 1; }

cd "$(dirname "$0")/.."

# shellcheck source=scripts/lib/bound.sh
. "$(dirname "$0")/lib/bound.sh"
TO=$(resolve_bound) || fail "$(bound_missing_message)"
docker compose version >/dev/null 2>&1 || fail "docker compose v2 not found"

# A public image with no healthcheck: Compose reports a running container without one as ready, so
# `keeper` is what makes the waited case reach zero rather than time out.
IMAGE="${OAF_UP_WAIT_CONTROL_IMAGE:-busybox:1.37.0}"
UP_TIMEOUT_S=120
DOWN_TIMEOUT_S=60
PULL_TIMEOUT_S=300

# Run id and attempt where CI has them, so the project is this run's and no other's: these names
# are torn down by project, never by a name pattern, which on a shared runner would reach another
# session's containers.
RUN_TAG="${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-$$}"

# Fetched up front, under its own bound and with its own message. A pull that fails during the
# measurement is a non-zero exit from `up --wait` that has nothing to do with the dependency, and
# the dangling case below is exactly where such an exit would otherwise be read as the result this
# check wanted. Removing the common transient is half of that; the other half is the check on WHY
# the dangling case failed, further down.
"$TO" "$PULL_TIMEOUT_S" docker pull -q "$IMAGE" >/dev/null 2>&1 \
  || fail "could not fetch the control image $IMAGE; this check has measured nothing"

WORK=$(mktemp -d) || fail "could not make a working directory"
PROJECTS=""
cleanup() {
  for p in $PROJECTS; do
    "$TO" "$DOWN_TIMEOUT_S" docker compose -p "$p" down -v --remove-orphans >/dev/null 2>&1 \
      || echo "WARN: teardown of project $p failed; remove it by hand" >&2
  done
  rm -rf "$WORK"
}
trap cleanup EXIT

cat > "$WORK/dangling.yaml" <<EOF
services:
  oneshot:
    image: $IMAGE
    command: ["true"]
    restart: "no"
  keeper:
    image: $IMAGE
    command: ["sleep", "600"]
EOF

# The only difference between the two files, so a pass here is about the dependency and nothing else.
cat > "$WORK/waited.yaml" <<EOF
services:
  oneshot:
    image: $IMAGE
    command: ["true"]
    restart: "no"
  keeper:
    image: $IMAGE
    command: ["sleep", "600"]
    depends_on:
      oneshot:
        condition: service_completed_successfully
EOF

# $1 fixture name. Releases that project, and with it its network, without waiting for the trap.
# A failure here is reported rather than swallowed: the trap will try again at exit, but if this
# did not work then the next fixture IS raised beside this one and the footprint claim below is
# false, which is worth a line in the log.
down_fixture() {
  local project="oaf-probe-upwait-$1-$RUN_TAG"
  "$TO" "$DOWN_TIMEOUT_S" docker compose -p "$project" -f "$WORK/$1.yaml" down -v --remove-orphans \
    >/dev/null 2>&1 \
    || echo "WARN: could not release $project before the next fixture; the trap will retry" >&2
}

# $1 fixture name. Prints nothing; returns the exit code `up --wait` gave.
up_wait() {
  local project="oaf-probe-upwait-$1-$RUN_TAG"
  PROJECTS="$PROJECTS $project"
  "$TO" "$UP_TIMEOUT_S" docker compose -p "$project" -f "$WORK/$1.yaml" up --wait >"$WORK/$1.out" 2>&1
}

bad=0

up_wait dangling && dangling_rc=0 || dangling_rc=$?
# Released before the waited fixture is raised, so this control never holds two stacks at once and
# so never two subnets. It did not cause glue#279 -- its projects were released at 12:14:26 and the
# two jobs that ran out of subnets failed at 12:16:08 and 12:19:06 -- but it runs on that host for
# as long as the smoke does, and one network is cheaper than two on a host with a measured ceiling.
# The verdict below reads $WORK/dangling.out, which is a file and outlives the containers.
down_fixture dangling
if [ "$dangling_rc" -eq 0 ]; then
  echo "FAIL a one-shot nobody waits for was accepted by \`up --wait\` (exit 0)"
  echo "     This host's Compose does not distinguish the shape #259 shipped, so the \`--wait\` in"
  echo "     scripts/smoke.sh is not evidence about it. Read the output below before changing"
  echo "     either file: the smoke is unguarded for as long as this says so."
  sed -n '1,20p' "$WORK/dangling.out"
  bad=1
elif ! grep -qE '^container .*oneshot.*exited' "$WORK/dangling.out"; then
  # The third answer, and the reason it is not folded into either of the other two: a non-zero exit
  # from a timeout, the daemon, or a fixture that could not be read is NOT evidence about a one-shot
  # nobody waits for. Accepting one would make this control report health on a run that measured
  # nothing -- and because the waited half can still pass, the whole check would exit 0. Compose
  # names the offending container on its own line, without the leading space its progress lines
  # carry; if a future version words it differently this says so and fails, which is the safe
  # direction for a check whose whole job is to not be vacuous.
  #
  # Why this pattern is specific rather than merely suggestive, measured on 5.3.1 over both
  # fixtures. Every progress line is ` Container <name> <State> ` -- leading space, capital C, and
  # a capitalised state including `Exited`. The line below is the only un-indented, lower-case one,
  # and Compose emits it as its ERROR: it is the statement of why `up --wait` could not succeed,
  # not a status. The waited fixture's output, which exits 0, contains `Container ... Exited` twice
  # and does not match this pattern at all. So a match is Compose naming the one-shot as the cause,
  # and the case and the anchor are both load-bearing -- do not add `-i`, and do not relax `^`.
  echo "FAIL \`up --wait\` failed on the dangling fixture, but not for the reason this measures"
  echo "     (exit $dangling_rc). Nothing in its output says the one-shot was what Compose"
  echo "     refused to finish on, so this run is 'could not look', not 'the control works'."
  sed -n '1,20p' "$WORK/dangling.out"
  bad=1
else
  echo "PASS a one-shot nobody waits for fails \`up --wait\` (exit $dangling_rc), named as the cause"
fi

up_wait waited && waited_rc=0 || waited_rc=$?
if [ "$waited_rc" -ne 0 ]; then
  echo "FAIL a one-shot a service waits for did NOT reach exit 0 (exit $waited_rc)"
  echo "     Without this half, a Compose that failed every \`up\` would satisfy the check above"
  echo "     and read as a working control. Something here is wrong beyond the dependency."
  sed -n '1,20p' "$WORK/waited.out"
  bad=1
else
  echo "PASS a one-shot a service waits for reaches exit 0"
fi

[ "$bad" -eq 0 ] || exit 1
echo "PASS \`docker compose up --wait\` distinguishes a dangling one-shot on this host"
