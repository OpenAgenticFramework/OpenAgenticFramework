#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# Cancel the unfinished runs of a pull request that has just closed (OpenAgenticFramework#390).
#
# WHY. Every heavy job here waits in one of two serialising lanes (see the `smoke` job in
# ci.yml). A run keeps its place in a lane after its pull request is merged or closed, and the heavy
# host then spends up to two and a half hours on a tree nobody is on any more while an open pull
# request waits for its required check. Measured on 2026-11-20: a glue pull request waited about
# three hours, and seven stale runs were cancelled by hand in two passes.
#
# Workflow-level supersession in ci.yml does not cover this: it cancels an OLDER run of the same
# ref when a NEWER one arrives, and a merge produces no newer run of the pull request's ref.
#
# WHAT IT WILL NOT DO. Three guards, each of which exits 0 without cancelling anything, because a
# reaper that cancels the wrong run is worse than the queue it is clearing:
#
#   * the pull request came from another repository (a fork). Its branch name is not this
#     repository's to interpret, and this repository's token could not cancel its runs anyway.
#   * the head branch is the default branch. A fork's `main` can be the head of a pull request
#     here, and cancelling by that branch name would cancel main's own runs -- the record of what
#     was merged, which ci.yml goes out of its way to keep.
#   * another pull request is still open from the same head branch. Its runs are not stale.
#
# AND IT DOES NOT REAP ITSELF. This script runs in a `pull_request` run, whose `head_branch` is the
# pull request's head branch -- the very branch it is about to clear. Without the two exclusions
# below its own run is in the `in_progress` list and it cancels itself, most likely before it has
# cancelled anything else. Both this run (`OAF_SELF_RUN_ID`) and every other run of this workflow
# (`OAF_SELF_WORKFLOW`, which covers a second close event for the same pull request) are left alone.
#
# And one guard that exits non-zero: every answer from the forge is checked for the branch it is
# about. `gh run list --branch` is a server-side filter, and "I could not look" and "there is
# nothing" are different answers -- a failed list is reported and fails the job rather than being
# read as an empty queue.
#
# Nothing here polls or waits, so there is no loop to bound.
set -euo pipefail

REPO=${GH_REPO:-}
PR=${OAF_CLOSED_PR:-}
HEAD_REF=${OAF_CLOSED_HEAD_REF:-}
HEAD_REPO=${OAF_CLOSED_HEAD_REPO:-}
DEFAULT_BRANCH=${OAF_DEFAULT_BRANCH:-main}
SELF_RUN_ID=${OAF_SELF_RUN_ID:-}
SELF_WORKFLOW=${OAF_SELF_WORKFLOW:-}
# The statuses the forge reports for a run that has not finished. The branch's runs are listed ONCE,
# with no `--status` filter, and these are kept here: the gh on a runner may be older than the
# forge, and an older gh refuses `--status pending` outright -- the status of a run waiting in a
# concurrency lane, which is exactly the run this reaper exists to clear. Filtering here works with
# every gh. `queued` and `pending` hold a place in a lane; a stale run that has STARTED is also
# spending the host; the forge has added names to this set before.
UNFINISHED=${OAF_UNFINISHED_STATUSES:-queued waiting requested pending in_progress}
LIMIT=${OAF_RUN_LIMIT:-100}

fail() { echo "FAIL $*" >&2; exit 1; }

case "$REPO" in
  */*) ;;
  *) fail "GH_REPO must be owner/name; it is '$REPO'" ;;
esac
case "$PR" in
  '' | *[!0-9]*) fail "OAF_CLOSED_PR must be a pull request number; it is '$PR'" ;;
esac
[ -n "$HEAD_REF" ] ||
  fail "OAF_CLOSED_HEAD_REF is empty; without a branch this would have to ask for every run"
# Not a nicety: without these this run is in its own kill list. See the comment at the top.
case "$SELF_RUN_ID" in
  '' | *[!0-9]*) fail "OAF_SELF_RUN_ID must be this run's id; it is '$SELF_RUN_ID'" ;;
esac
[ -n "$SELF_WORKFLOW" ] || fail "OAF_SELF_WORKFLOW is empty; this run would be in its own kill list"

if [ "$HEAD_REPO" != "$REPO" ]; then
  echo "SKIP #$PR came from '$HEAD_REPO', not $REPO: its runs are not this repository's to cancel"
  exit 0
fi
if [ "$HEAD_REF" = "$DEFAULT_BRANCH" ]; then
  echo "SKIP #$PR was opened from $DEFAULT_BRANCH: cancelling by that branch name would cancel" \
       "main's own runs"
  exit 0
fi

# `python3 -I` throughout: the runner's working directory is a checkout, and an isolated
# interpreter cannot import a file planted beside it in place of a standard-library module.
if ! others=$(gh pr list --repo "$REPO" --state open --head "$HEAD_REF" --limit 100 \
                --json number,headRefName 2>&1); then
  fail "could not ask the forge for open pull requests on '$HEAD_REF': $others"
fi
if ! others=$(printf '%s' "$others" | python3 -I -c '
import json, sys
want, mine = sys.argv[1], sys.argv[2]
try:
    rows = json.load(sys.stdin)
except ValueError as exc:
    sys.exit("could not read the pull request list as JSON: %s" % (exc,))
if not isinstance(rows, list):
    sys.exit("the pull request list was not a list")
for row in rows:
    if row.get("headRefName") != want:
        sys.exit("the forge listed a pull request on %r, not %r" % (row.get("headRefName"), want))
    if str(row.get("number")) != mine:
        print(row["number"])
' "$HEAD_REF" "$PR"); then
  fail "the forge's open pull requests on '$HEAD_REF' could not be read: $others"
fi
if [ -n "$others" ]; then
  echo "SKIP '$HEAD_REF' still has open pull request(s) $(echo "$others" | tr '\n' ' ')" \
       "whose runs are not stale"
  exit 0
fi

if ! out=$(gh run list --repo "$REPO" --branch "$HEAD_REF" --limit "$LIMIT" \
             --json databaseId,headBranch,workflowName,status 2>&1); then
  fail "could not list the runs on '$HEAD_REF': $out"
fi
# The server was asked for one branch; this asserts it answered about that branch. A filter the
# forge stops honouring would otherwise hand this script another branch's runs to cancel.
if ! ids=$(printf '%s' "$out" | python3 -I -c '
import json, sys
want, self_id, self_workflow, unfinished, limit = sys.argv[1], sys.argv[2], sys.argv[3], set(sys.argv[4].split()), int(sys.argv[5])
try:
    rows = json.load(sys.stdin)
except ValueError as exc:
    sys.exit("could not read the run list as JSON: %s" % (exc,))
if not isinstance(rows, list):
    sys.exit("the run list was not a list")
# A full page may have left older runs out, and an unfinished one among them would be missed.
if len(rows) >= limit:
    sys.exit("the branch has %d or more runs; the list may be truncated, raise OAF_RUN_LIMIT" % (limit,))
for row in rows:
    if row.get("headBranch") != want:
        sys.exit("the forge answered about branch %r, not %r" % (row.get("headBranch"), want))
    status = row.get("status")
    if not isinstance(status, str) or not status:
        sys.exit("run %r has no status" % (row.get("databaseId"),))
    if status not in unfinished:
        continue
    # This run, and any other run of this workflow, are not stale work: they are the reaper.
    if str(row.get("databaseId")) == self_id:
        continue
    if row.get("workflowName") == self_workflow:
        continue
    print(row["databaseId"])
' "$HEAD_REF" "$SELF_RUN_ID" "$SELF_WORKFLOW" "$UNFINISHED" "$LIMIT" 2>&1); then
  fail "the forge's runs on '$HEAD_REF' could not be read: $ids"
fi

# Only digits reach `gh run cancel`, so nothing a malformed answer carries becomes a shell word.
ids=$(printf '%s\n' "$ids" | grep -xE '[0-9]+' | sort -u || true)
if [ -z "$ids" ]; then
  echo "PASS no unfinished run on '$HEAD_REF' (#$PR)"
  exit 0
fi

wanted=$(printf '%s\n' "$ids" | wc -l | tr -d ' ')
done_count=0
refused=""
for id in $ids; do
  if err=$(gh run cancel "$id" --repo "$REPO" 2>&1 >/dev/null); then
    echo "cancelled run $id on '$HEAD_REF' (#$PR)"
    done_count=$((done_count + 1))
    continue
  fi
  # A refused cancel is fine only if the run has finished since the list (it answers 409, as does
  # one another pass already cancelled). Ask the forge rather than read the error text: a token
  # that may not cancel (403, e.g. a read-only Dependabot token) must fail here, not read as
  # "nothing left to do".
  if state=$(gh run view "$id" --repo "$REPO" --json status -q .status 2>/dev/null) \
    && [ "$state" = "completed" ]; then
    echo "WARN run $id did not cancel; it had already finished" >&2
  else
    echo "ERROR run $id did not cancel and is ${state:-in an unknown state}: $err" >&2
    refused="$refused $id"
  fi
done
if [ -n "$refused" ]; then
  fail "could not cancel unfinished run(s)$refused on '$HEAD_REF' (#$PR); cancelled $done_count of $wanted"
fi
echo "PASS cancelled $done_count of $wanted unfinished run(s) on '$HEAD_REF' (#$PR)"
