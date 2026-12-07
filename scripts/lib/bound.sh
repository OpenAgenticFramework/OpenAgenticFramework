# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# The bounding command every gate's long-running steps run under, resolved once (#185).
#
# `timeout` is GNU coreutils and **macOS does not have it**; Homebrew's coreutils installs the same
# program as `gtimeout`. Two of the three development boxes are macOS, so a script that names
# `timeout` and nothing else is a gate those two cannot run — which is how this gate came to be
# driven by hand instead, and a gate reimplemented by hand is a different gate.
#
# Sourced rather than copied, because the assumption was stated in two scripts already and the next
# one should get it right by asking rather than by remembering:
#
#   . "$(dirname "$0")/lib/bound.sh"
#   BOUND=$(resolve_bound) || die "$(bound_missing_message)"
#   echo "bounded by: $BOUND"
#   "$BOUND" 60 docker compose config ...
#
# It does **not** fall back to running unbounded. A step that can hang is the reason the bound is
# there; dropping it on a host that lacks the tool would turn a gate that refuses into a gate that
# waits for ever, which is the failure this file exists to avoid being the cure for.

# Prints the path of the bounding command, or nothing with a non-zero status when there is none.
resolve_bound() {
  command -v timeout 2>/dev/null || command -v gtimeout 2>/dev/null || return 1
}

# What to tell somebody who has neither, naming both candidates and how to get one.
bound_missing_message() {
  printf '%s' "neither timeout nor gtimeout found: both are GNU coreutils, which macOS does not ship (brew install coreutils installs it as gtimeout). The runs that can hang are bounded by it, so this gate refuses rather than running unbounded."
}
