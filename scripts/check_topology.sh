#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# The compose topology gate: scripts/check_topology.py over resolved `docker compose config`
# output, with its negative controls. Run from anywhere; CI runs it in "Smoke (docker compose)"
# **through scripts/smoke.sh:106**, not as a step of its own -- so grepping the workflows for this
# file's name finds nothing and says nothing. (#185 did exactly that and briefly recorded the gate
# as unwired; the Smoke job's log settles it, carrying this script's own output under that step.)
#
#   scripts/check_topology.sh
#
# Twenty-five runs of the checker, and the controls are the point of twenty-three of them:
#
#   1. the committed install, which must pass;
#   2. a release that emits every service (tests/fixtures/topology/release-everything.yaml), which
#      must also pass -- the legitimate configuration, and the only place the four gated services
#      are resolved at all;
#   3. twelve VIOLATION controls (1, 2, 3, 4, 12, 14, 15, 16, 17, 19, 20, 21). Each plants something a rule forbids, three of
#      them in a spelling that defeated the text assertions on OpenAgenticFramework#154 -- an
#      inline flow list, a quoted source, a volume alias -- the fourth with no `ports:` key at
#      all, the fifth one service holding another service's service token, and the sixth a reader
#      naming a token file it does not hold. The last three are
#      OpenAgenticFramework#211's: the one-shot handed the master-key volume back, a third service
#      taking root over it, and a holder that is NOT root -- the direction that breaks an install
#      rather than widening it, because a fresh named volume is root-owned and the entry point
#      refuses what it cannot prepare. Each
#      must fail ITS OWN rule and leave the other two passing. A guard that cannot fail on the
#      spelling that motivated it is the old guard with a new name; a control that fails for some
#      other reason has not exercised the rule it was written for.
#   4. eleven REFUSAL controls (5 ... 11, 13, 18, 22, 23). Each plants a route into a container, or a
#      statement about how many containers there are, that no rule
#      reads -- a bind-backed named volume, `volumes_from`, `secrets:`, the runner's PID namespace, a
#      shadowing mount, a bind of the engine's own volume storage, a host network joined through
#      `networks:`, a stray token volume, and a config filled from outside the document (inline
#      `content:` is modelled since the thin slice; nothing else about `configs:` is). The right
#      answer to each is "I could not see", so each must exit 2 and must report NO rule at all: a
#      refusal that still printed `PASS rule 2` would be claiming the thing it just declined to
#      check. The first seven were each measured passing all three rules before the key allowlist
#      refused them.
#
# Every check prints PASS or FAIL <why>, and a step that could not run says so and fails. The
# commands that can hang -- `docker compose`, the generator, the checker -- each run under the
# bounding command resolved by scripts/lib/bound.sh (`timeout`, or `gtimeout` from Homebrew
# coreutils on macOS); the small shell utilities around them do not. The run prints which one it
# used: a gate that does not name its own instrument is one nobody can reproduce.
set -u
cd "$(dirname "$0")/.."

FIX=tests/fixtures/topology
T=60                     # seconds for any one `docker compose config` or checker run
rc=0
fail() { echo "FAIL $*"; rc=1; }
died() { echo "FAIL the compose topology gate did not run: $*"; exit 1; }

TMP=$(mktemp -d) || died "could not make a temporary directory"
trap 'rm -rf "$TMP"' EXIT

command -v python3 >/dev/null || died "python3 not found"
# shellcheck source=scripts/lib/bound.sh
. "$(dirname "$0")/lib/bound.sh"
TO=$(resolve_bound) || died "$(bound_missing_message)"
echo "bounded by: $TO"
"$TO" "$T" docker compose version >/dev/null 2>&1 || died "docker compose v2 not found"
echo "compose: $("$TO" "$T" docker compose version --short 2>/dev/null)"

# Resolve one compose file (plus any override) to JSON. Keeps "could not look" separate from
# "looked and it was wrong": a config that will not resolve is reported as itself, never as a clean
# topology.
resolve() {  # resolve <out.json> <file> [override...]
  local out=$1; shift
  local args=() f
  for f in "$@"; do args+=(-f "$f"); done
  if ! "$TO" "$T" docker compose "${args[@]}" config --format json > "$out" 2> "$TMP/err"; then
    echo "--- docker compose config"; cat "$TMP/err"
    return 1
  fi
}

# The checker's own exit codes carry two different answers and the gate must not merge them:
# 1 means a rule was evaluated and violated, 2 means the document could not be read at all.
topology() {  # topology <out.json>; prints the checker's lines, returns its status
  "$TO" "$T" python3 -I scripts/check_topology.py "$1" 2>&1
}

check() {  # check <label> <out.json>
  local label=$1 out
  out=$(topology "$2"); local status=$?
  printf '%s\n' "$out" | sed 's/^/  /'
  # A status of 0 is not enough: the checker must have named all three rules. Dropping one from
  # the set it runs is the fault this whole gate exists to catch, so it is checked here too rather
  # than trusted to the exit code.
  # `sed -E`, because `\|` alternation in a basic regular expression is a GNU extension that BSD
  # sed does not have: on macOS this matched nothing, `named` was always 0, and the gate reported
  # the committed install as failing when the checker had just passed all three rules. Extended
  # syntax means the same thing to both seds. (#185, found by running this on a Mac at all.)
  named=$(printf '%s\n' "$out" | sed -nE 's/^(PASS|FAIL) (rule [123]).*/\2/p' | sort -u | wc -l)
  case "$status" in
    0) if [ "$named" -eq 3 ]; then echo "PASS $label"
       else fail "$label: the check exited 0 having named $named of 3 rules"; fi ;;
    1) fail "$label: a rule above was evaluated and violated" ;;
    2) fail "$label: the resolved document could not be read, so nothing was checked" ;;
    124) fail "$label: the check did not finish within ${T}s" ;;
    *) fail "$label: the check exited $status" ;;
  esac
}

# 1. The committed install.
if resolve "$TMP/real.json" compose.yaml; then
  check "the committed compose.yaml satisfies the three rules" "$TMP/real.json"
else
  fail "compose.yaml would not resolve"
fi

# 2. A release that emits every service. Generated, not committed: compose.yaml is the install and
# must stay the install.
if "$TO" "$T" python3 -I scripts/gen_compose.py "$FIX/release-everything.yaml" > "$TMP/everything.yaml"; then
  if resolve "$TMP/all.json" "$TMP/everything.yaml"; then
    check "a release emitting every service satisfies the three rules" "$TMP/all.json"
  else
    fail "the every-service release would not resolve"
  fi
else
  fail "the every-service release would not generate"
fi

# The alias control is only a control if its two keys are one volume, so that is measured rather
# than assumed, and the real resolved name is what the control is given.
if [ -s "$TMP/all.json" ]; then
  secrets_name=$("$TO" "$T" python3 -I -c '
import json, sys
v = json.load(open(sys.argv[1])).get("volumes", {}).get("oaf-secrets", {}).get("name")
if not isinstance(v, str) or not v:
    sys.exit(1)
print(v)
' "$TMP/all.json" 2>/dev/null) || { fail "could not read the resolved name of the oaf-secrets volume"; secrets_name=; }
else
  fail "no resolved every-service document, so the controls below cannot be set up"
  secrets_name=
fi
export OAF_CONTROL_SECRETS_VOLUME="$secrets_name"

# 3. The violation controls: each fails its own rule, and only its own.
controls=(
  "1|$FIX/control-1-ports-inline-flow-list.yaml"
  "2|$FIX/control-2-socket-quoted-source.yaml"
  "3|$FIX/control-3-secrets-volume-alias.yaml"
  "1|$FIX/control-4-ports-host-network.yaml"
  "3|$FIX/control-12-token-of-another-service.yaml"
  "3|$FIX/control-14-token-setting-names-another-path.yaml"
  "3|$FIX/control-15-master-keys-held-by-another-service.yaml"
  "3|$FIX/control-16-allowed-file-mounted-twice.yaml"
  "3|$FIX/control-17-listener-holds-master-keys-read-only.yaml"
  "3|$FIX/control-19-one-shot-holds-master-keys-again.yaml"
  "3|$FIX/control-20-a-third-root-service-holds-master-keys.yaml"
  "3|$FIX/control-21-a-holder-that-is-not-root.yaml"
)
for spec in "${controls[@]}"; do
  n=${spec%%|*}; file=${spec#*|}
  label="violation control for rule $n ($(basename "$file"))"
  [ -f "$file" ] || { fail "$label: the control file is missing"; continue; }
  [ -s "$TMP/everything.yaml" ] || { fail "$label: no base document to plant it in"; continue; }
  name=$(basename "$file" .yaml)
  if ! resolve "$TMP/$name.json" "$TMP/everything.yaml" "$file"; then
    fail "$label: the planted configuration would not resolve"
    continue
  fi
  if [ "$name" = control-3-secrets-volume-alias ]; then
    # The alias and the real key must resolve to one name, or nothing was aliased.
    same=$("$TO" "$T" python3 -I -c '
import json, sys
v = json.load(open(sys.argv[1])).get("volumes", {})
print("yes" if v.get("loot", {}).get("name") and v["loot"]["name"] == v.get("oaf-secrets", {}).get("name") else "no")
' "$TMP/$name.json" 2>/dev/null)
    [ "$same" = yes ] || { fail "$label: the alias does not resolve to the secrets volume, so the control proves nothing"; continue; }
  fi
  out=$(topology "$TMP/$name.json"); status=$?
  printf '%s\n' "$out" | sed 's/^/  /'
  # Its own rule failed, and the other two PASSED -- compared as SETS against the exact complement,
  # not counted. A count of lines was satisfied by two lines naming one rule; a count of distinct
  # names was satisfied by `FAIL rule 1`, `PASS rule 1`, `PASS rule 2` with rule 3 never reported.
  # Set equality on both halves also rejects a rule appearing in both.
  failed_rules=$(printf '%s\n' "$out" | sed -n 's/^FAIL \(rule [123]\).*/\1/p' | sort -u | paste -sd, -)
  passed_rules=$(printf '%s\n' "$out" | sed -n 's/^PASS \(rule [123]\).*/\1/p' | sort -u | paste -sd, -)
  want_pass=$(printf 'rule 1\nrule 2\nrule 3\n' | grep -vxF "rule $n" | paste -sd, -)
  if [ "$status" -ne 1 ]; then
    fail "$label: the check exited $status, not 1 -- it did not report the planted violation"
  elif [ "$failed_rules" != "rule $n" ]; then
    fail "$label: the rules that failed were '$failed_rules', not exactly 'rule $n'"
  elif [ "$passed_rules" != "$want_pass" ]; then
    fail "$label: the rules that passed were '$passed_rules', not exactly '$want_pass'"
  else
    echo "PASS $label"
  fi
done

# 4. The refusal controls: each plants a route no rule reads, so the only honest answer is that the
# document cannot be read. Exit 2, the field named, and NO rule reported either way.
routes=(
  "$FIX/control-5-socket-via-volume-driver-opts.yaml|driver_opts"
  "$FIX/control-6-secrets-via-volumes-from.yaml|volumes_from"
  "$FIX/control-7-secrets-mounts-another-file.yaml|secrets"
  "$FIX/control-8-socket-via-runner-pid-namespace.yaml|pid"
  "$FIX/control-9-nested-mount-targets.yaml|sit one at or under the other"
  "$FIX/control-10-secrets-via-engine-volume-storage.yaml|binds the host path"
  "$FIX/control-11-ports-via-host-network.yaml|external"
  "$FIX/control-13-stray-token-volume.yaml|oaf-token-* family"
  "$FIX/control-18-config-from-outside-the-document.yaml|top-level config planted"
  "$FIX/control-22-replicas-on-a-published-port.yaml|written about one container per service"
  # The backticks are escaped: inside a double-quoted element they are command substitution, and
  # unescaped they ran `deploy.placement`, leaving the expected text as the bare prefix "non-empty ".
  # The control still passed -- on a truncated string that matches any refusal saying "non-empty".
  "$FIX/control-23-deploy-places-a-container.yaml|non-empty \`deploy.placement\`"
  "$FIX/control-24-a-label-beside-the-descriptor-digest.yaml|service api's \`labels\` carries com.docker.compose.service"
)
for spec in "${routes[@]}"; do
  file=${spec%%|*}; want_text=${spec#*|}
  label="refusal control ($(basename "$file"))"
  [ -f "$file" ] || { fail "$label: the control file is missing"; continue; }
  [ -s "$TMP/everything.yaml" ] || { fail "$label: no base document to plant it in"; continue; }
  name=$(basename "$file" .yaml)
  if ! resolve "$TMP/$name.json" "$TMP/everything.yaml" "$file"; then
    fail "$label: the planted configuration would not resolve"
    continue
  fi
  out=$(topology "$TMP/$name.json"); status=$?
  printf '%s\n' "$out" | sed 's/^/  /'
  rules_named=$(printf '%s\n' "$out" | grep -c '^\(PASS\|FAIL\) rule [123]')
  if [ "$status" -ne 2 ]; then
    fail "$label: the check exited $status, not 2 -- it answered where it should have declined"
  elif ! printf '%s\n' "$out" | grep -qF "$want_text"; then
    fail "$label: the check declined, but without naming '$want_text'"
  elif [ "$rules_named" -ne 0 ]; then
    fail "$label: the check declined and still reported $rules_named rule(s); a refusal claims none"
  else
    echo "PASS $label"
  fi
done

[ "$rc" = 0 ] && echo "PASS the compose topology gate" || echo "FAIL the compose topology gate"
exit "$rc"
