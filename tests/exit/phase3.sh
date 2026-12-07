#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# The phase 3 exit run (glue#79, plan Task 15), the automated half, on the exact pins of
# release.yaml. One command:
#
#   tests/exit/phase3.sh
#
# It brings up a fresh install (scripts/first_run.sh, OAF_FIRSTRUN_SUITE=phase3), sets it up in a real
# browser, and runs tests/integration/test_phase3_exit.py against it. Every check prints one line,
# `EXIT-LINE <check>: PASS`, `FAIL -- <why>` or `NOT RUN -- <why>` (tests/exit/check_lines.py), and
# the run exits non-zero unless every line is PASS. NOT RUN fails like FAIL.
#
# The assistant exit test (glue#76) needs a tenant test key: OAF_LIVE_KEY (with OAF_LIVE_PROVIDER and
# OAF_LIVE_MODEL), on demand only, never in CI. Without it that line is NOT RUN.
#
# Check 4, E4 (an engine A agent edits a file in its box and returns it as an artifact), runs after
# the install, outside it: tests/exit/engine_a_live.sh runs oaf-engines' live test at the pinned
# engines-engine-a commit with the CLI from that pinned image, and prints its own EXIT-LINE. It
# needs the same OAF_LIVE_KEY and OAF_LIVE_MODEL; without them it is NOT RUN, which fails the run.
# A selection (OAF_P3_CASES, exit 75) is not the gate, so E4 is not run after one.
#
# Heavy: the runner host, the build host or the self-hosted runner only. The stack is a project of its own
# (OAF_FIRSTRUN_PROJECT, default oaf-firstrun-<pid>) and is always torn down.
set -u
cd "$(dirname "$0")/../.."
OAF_FIRSTRUN_SUITE=phase3 scripts/first_run.sh
rc=$?
[ "$rc" = 75 ] && exit 75
tests/exit/engine_a_live.sh
e4=$?
[ "$rc" = 0 ] && [ "$e4" = 0 ] && exit 0
exit 1
