# The separate-hosts gate's gateway image (tests/topology/run.sh builds it locally and pushes it
# nowhere): WireGuard's userspace tool for the kernel module, socat for the forwards, tcpdump for
# the encryption check. The base is the one the repository's stubs already pin.
FROM python:3.12-alpine3.22@sha256:a190708a2dec1bd18b1decb539f8e8f5407abaa9bf39cacda583f7f8c11db322
RUN apk add --no-cache wireguard-tools-wg socat tcpdump iproute2
