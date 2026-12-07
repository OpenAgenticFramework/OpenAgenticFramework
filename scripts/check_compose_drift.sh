#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# compose.yaml must be exactly what the generator makes from release.yaml (ADR 0021 point 3).
# Usage: scripts/check_compose_drift.sh [compose-file]   (default: compose.yaml)
set -u
cd "$(dirname "$0")/.."
target="${1:-compose.yaml}"
[ -f "$target" ] || { echo "FAIL $target missing"; exit 1; }
want=$(python3 -I scripts/gen_compose.py release.yaml) || { echo "FAIL generator refused release.yaml"; exit 1; }
if ! diff -u --label generated --label "$target" <(printf '%s\n' "$want") "$target"; then
  echo "FAIL $target differs from the generator's output; regenerate:"
  echo "  python3 -I scripts/gen_compose.py release.yaml > compose.yaml"
  exit 1
fi
# No built-in database password (oaf-api#102): no user:password default may come back.
if grep -nE 'oaf:oaf|:-oaf\}|PASSWORD:' "$target"; then
  echo "FAIL $target carries a typed database password or a password default"
  exit 1
fi
echo "PASS $target matches release.yaml"
