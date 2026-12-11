# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# Sourced, not run: pick a free pair of /24s inside 172.28.0.0/16 for one compose project, so two
# installs on one host -- the CI jobs that run in parallel on the same runner -- do not both ask
# Docker for the generator's fixed subnets and have the second `up` refused for an overlap.
#
# The generator pins `internal` at 172.28.0.0/24 and `edge` at 172.28.1.0/24 with the runner at
# 172.28.0.10 (rulings RA2 and RA3, OpenAgenticFramework#227), and takes each as an override. Any
# pair inside 172.28.0.0/16 keeps the runner's platform networks covering it, so the runner still
# starts. This reads the subnets of every existing Docker network and takes the first even third
# octet whose /24 and the next one overlap none of them, skipping 0 so the defaults stay free for an
# install a person runs by hand. It does not reserve anything: a project started between this pick
# and its `up` can still take the pair, and then the `up` fails naming the overlap, which is loud.
#
# So every choice below is made AT RANDOM among the free candidates, not the first free one. Taking
# the first made every install that started in the same second pick the same /24s: on 2026-12-11,
# with the chaos scenarios started side by side, a workflow chaos install lost all three of its `up`
# attempts in two seconds to "Pool overlaps", because its retry re-picked the same first free /24
# its neighbour was creating at that moment. Among a hundred-odd free pairs, two simultaneous picks
# now meet rarely, and a retry re-picks somewhere else.
#
# It also picks one more free /24 for the test-only stubs' bridges (the provider stub and the mail
# catcher, the model stub, the GitHub stub, the diag-sink), one /26 each. Left to Docker's default pool, each of
# those takes the next free 172.x.0.0/16, and on a busy host that is 172.30.0.0/16 -- the runner's
# whole per-run box pool (ruling RA2) -- and every run then fails with "create_network answered
# 507". Inside 172.28.0.0/16 they can never take it.
#
# Exports OAF_INTERNAL_SUBNET, OAF_INTERNAL_IP_RANGE (the upper half of `internal`, the only part
# Docker may hand out, so the runner's and broker's fixed addresses in the lower half are never
# taken), OAF_EDGE_SUBNET, OAF_RUNNER_ADDRESS, OAF_BROKER_ADDRESS,
# OAF_FIRSTRUN_STUB_SUBNET, OAF_SLICE_STUB_SUBNET, OAF_SLICE2_GITHUB_STUB_SUBNET,
# OAF_SLICE2_GITHUB_GATEWAY, OAF_DIAG_SINK_SUBNET, OAF_P3_FEED_STUB_SUBNET and OAF_P3_FEED_GATEWAY,
# or returns non-zero.
#
# The GitHub stub's bridge is the one picked outside 172.28.0.0/16: its **gateway** is where that
# stub is published, and a gateway inside the installation's own networks is refused by the egress
# check as class 1 whatever the allowlist says. Per project rather than per host, so two stub-using
# stacks can run side by side (OpenAgenticFramework#419).
pick_subnets() {
  local taken octet
  # `|| true`: a network a parallel job removes between `ls` and `inspect` makes inspect exit 1
  # while still printing the rest, and that is the case this file exists for. An unreachable
  # engine yields nothing here and the `up` then fails loudly on its own.
  taken=$(docker network ls -q | xargs -r docker network inspect \
            --format '{{range .IPAM.Config}}{{.Subnet}} {{end}}' 2>/dev/null || true)
  octet=$(python3 -I -c '
import ipaddress, random, sys
taken = [ipaddress.ip_network(s, strict=False) for s in sys.argv[1].split() if "." in s]
def free(net):
    return not any(net.overlaps(t) for t in taken)
rng = random.SystemRandom()
def pick(candidates):
    found = list(candidates)
    return rng.choice(found) if found else None
pair = pick(third for third in range(2, 254, 2)
            if all(free(ipaddress.ip_network(f"172.28.{third + i}.0/24")) for i in (0, 1)))
stubs = pick(third for third in range(2, 255)
             if third not in (pair, (pair or 0) + 1) and free(ipaddress.ip_network(f"172.28.{third}.0/24")))
# The GitHub stub bridge is picked OUTSIDE 172.28.0.0/16, unlike the other three, and the reason is
# the egress check rather than tidiness. Its gateway is what the broker connects to (the stub
# answers api.github.com there, on 443, because that route URL names no port), and address_check.py
# refuses the installation own networks as class 1, which no allowlist entry lifts. 172.28/16 is
# one of those, so a gateway inside it could never be a destination; a private address outside it
# is class 2 and is admitted by the entry the suites already add. 172.30/16 is the runner per-run
# box pool, skipped for the same reason, and 172.17 is the Docker default bridge. What this buys:
# the address is PER PROJECT, so two stub-using stacks no longer contend for one host 443 (#419).
# Random within the FIRST /16 that has room, not across all ten: every /16 one of these touches is
# one the Docker default pool can no longer hand out whole, so they stay packed as they were.
def stub26(exclude=None):
    for second in range(18, 28):
        # `.0/26` only: the gateway is derived below as the `.1` of that subnet.
        got = pick(f"172.{second}.{third}.0/26" for third in range(0, 255)
                   if f"172.{second}.{third}.0/26" != exclude
                   and free(ipaddress.ip_network(f"172.{second}.{third}.0/26")))
        if got:
            return got
    return None
gh = stub26()
if gh is None:
    sys.exit("no free /26 for the GitHub stub bridge in 172.18-172.27; another Docker network on "
             "this host may hold them all")
# The feed stub (phase 3, #76) needs its own gateway for the same reason, and its own because the
# GitHub stub holds 443 on that one: a credential-free route is https on 443, no port of its own.
feed = stub26(exclude=gh)
if feed is None:
    sys.exit("no second free /26 for the feed stub bridge in 172.18-172.27; another Docker network "
             "on this host may hold them all")
if pair is None or stubs is None:
    sys.exit("no free pair of /24s and a third left in 172.28.0.0/16; another Docker network on this "
             "host may hold the whole /16 (the default Docker pool hands out 172.17-31 as /16s)")
print(pair, stubs, gh, feed)
' "$taken") || return 1
  # Four values on one line: the platform pair's third octet, the stubs' third octet, and the
  # GitHub and feed stubs' own /26s from outside the platform networks.
  local picked="$octet"
  octet=${picked%% *}
  local rest=${picked#* }
  local stubs=${rest%% *}
  rest=${rest#* }
  local gh_subnet=${rest%% *}
  local feed_subnet=${rest#* }
  export OAF_INTERNAL_SUBNET="172.28.${octet}.0/24"
  export OAF_INTERNAL_IP_RANGE="172.28.${octet}.128/25"
  export OAF_EDGE_SUBNET="172.28.$((octet + 1)).0/24"
  export OAF_RUNNER_ADDRESS="172.28.${octet}.10"
  export OAF_BROKER_ADDRESS="172.28.${octet}.11"
  export OAF_FIRSTRUN_STUB_SUBNET="172.28.${stubs}.0/26"
  export OAF_SLICE_STUB_SUBNET="172.28.${stubs}.64/26"
  # Outside the platform networks, and its gateway is the address the stub is published on: one per
  # project rather than one per host (#419). Docker gives a bridge the subnet's first address as
  # its gateway, and the fixture pins the same value so nothing has to assume it.
  export OAF_SLICE2_GITHUB_STUB_SUBNET="$gh_subnet"
  export OAF_SLICE2_GITHUB_GATEWAY="${gh_subnet%.0/26}.1"
  export OAF_DIAG_SINK_SUBNET="172.28.${stubs}.192/26"
  # The feed stub's bridge (tests/fixtures/feed-stub/), the same shape for the same reason.
  export OAF_P3_FEED_STUB_SUBNET="$feed_subnet"
  export OAF_P3_FEED_GATEWAY="${feed_subnet%.0/26}.1"
}
