#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

# Slice 2's demo through the API (plan 2026-11-11-repo-slice.md, section 1, steps 1-5): a
# `github_token` connection, an agent with the four built-in tools bound to it, a published version,
# a run, its events until terminal, and the pull request it opened. The same calls the E2E makes
# (e2e/repo_slice/test_repo_slice.py), for a person on a live install with a real provider and a
# real sandbox repository (S20, section 7). It brings nothing up and tears nothing down.
#
# Needs: python3 and a signed-in install. Settings, from the environment:
#   OAF_DEMO_API_URL       the API's base URL                         (default http://localhost:8000)
#   OAF_DEMO_ORIGIN        the UI origin the API allows               (default http://localhost:8080)
#   OAF_DEMO_BEARER_FILE   a file holding a session access token or an API key of a workspace
#                          admin, mode 0600 (never an argument, never echoed)
#   OAF_DEMO_PROVIDER_ID   an existing provider (prv_...) whose model calls tools
#   OAF_DEMO_MODEL         that provider's model name
#   OAF_DEMO_REPOSITORY    owner/name of the sandbox repository the token reaches
#   OAF_DEMO_BASE_REF      the branch the pull request targets         (default main)
#   OAF_DEMO_CONNECTION_ID reuse an existing connection instead of creating one
#
# The GitHub token is read with echo off when standard input is a terminal, or as one line from a
# pipe (a secret manager, a 0600 file) otherwise, only when a connection is created, and
# goes from there into the request body: never into a file, a variable that is exported, an
# argument or this script's output. Create it as docs/operations/repo-slice.md says: fine-grained,
# that one repository, contents write, pull requests write, metadata read, an expiry. The egress
# allowlist must already admit the provider (route kind `provider`); api.github.com and github.com
# are public and need no entry.
set -u
set -o pipefail
cd "$(dirname "$0")/.."

fail() { echo "FAIL: $*" >&2; exit 1; }
command -v python3 >/dev/null || fail "python3 not found"
: "${OAF_DEMO_BEARER_FILE:?a file holding the access token}"
: "${OAF_DEMO_PROVIDER_ID:?the provider id}"
: "${OAF_DEMO_MODEL:?the model name}"
: "${OAF_DEMO_REPOSITORY:?owner/name}"
[ -r "$OAF_DEMO_BEARER_FILE" ] || fail "cannot read $OAF_DEMO_BEARER_FILE"

# The program is passed with -c so standard input stays the person's (the token line).
program=$(cat <<'PY'
import json, os, sys, time, urllib.error, urllib.request, uuid

API = os.environ.get("OAF_DEMO_API_URL", "http://localhost:8000").rstrip("/")
ORIGIN = os.environ.get("OAF_DEMO_ORIGIN", "http://localhost:8080")
with open(os.environ["OAF_DEMO_BEARER_FILE"]) as fh:
    BEARER = fh.read().strip()
TOOLS = ("files.list", "files.read", "files.write", "git.open_pull_request")
TERMINAL = {"succeeded", "failed", "cancelled", "timed_out"}


def call(method, path, body=None, headers=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(API + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {BEARER}")
    req.add_header("Origin", ORIGIN)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw, status = resp.read(), resp.status
    except urllib.error.HTTPError as exc:
        raw, status = exc.read(), exc.code
    out = json.loads(raw) if raw else None
    if status >= 300:
        code = out.get("error", {}).get("code") if isinstance(out, dict) else None
        sys.exit(f"FAIL: {method} {path}: {status} {code}")
    return out


conn_id = os.environ.get("OAF_DEMO_CONNECTION_ID")
if not conn_id:
    if sys.stdin.isatty():
        import getpass
        token = getpass.getpass("GitHub token (not echoed): ").strip()
    else:
        token = sys.stdin.readline().strip()  # piped: from a file or a secret manager, never typed
    if not token:
        sys.exit("FAIL: no token on standard input")
    conn = call("POST", "/v1/connections", {
        "kind": "github_token", "name": "demo repo",
        "settings": {"repository": os.environ["OAF_DEMO_REPOSITORY"]}, "secret": {"token": token}})
    del token
    conn_id = conn["id"]
    print(f"demo: connection {conn_id} ({conn['status']})")

agent = call("POST", "/v1/agents", {"name": f"Repo demo {uuid.uuid4().hex[:6]}"})
drafted = call("PATCH", f"/v1/agents/{agent['id']}", {
    "prompt": "Add a file HELLO.md that says hello, then open a pull request.",
    "model": {"provider_id": os.environ["OAF_DEMO_PROVIDER_ID"], "model_name": os.environ["OAF_DEMO_MODEL"]},
    "engine": {"engine_id": "minimal", "version": "0.2.0"},
    "engine_settings": {"git": {"connection_id": conn_id, "base_ref": os.environ.get("OAF_DEMO_BASE_REF", "main")}},
    "tools": [{"tool_id": t, "approval_off": t == "git.open_pull_request",
               "safe_after_untrusted": t == "git.open_pull_request"} for t in TOOLS],
}, {"If-Match": f'"{agent["revision"]}"'})
version = call("POST", f"/v1/agents/{agent['id']}/publish", None, {"If-Match": f'"{drafted["revision"]}"'})
print(f"demo: agent {agent['id']} version {version['version']}")
run = call("POST", "/v1/runs", {"definition": {"kind": "agent", "id": agent["id"], "version": version["version"]},
                                "input": {"message": "Do the task."}}, {"Idempotency-Key": str(uuid.uuid4())})
print(f"demo: run {run['id']}")

after, deadline = None, time.monotonic() + 600
while time.monotonic() < deadline:
    batch = call("GET", f"/v1/runs/{run['id']}/events" + (f"?after={after}" if after else ""))
    for e in batch.get("items", []):
        p = e.get("payload") or {}
        extra = p.get("tool_id") or p.get("code") or ""
        print(f"demo: event {e['type']} {extra}".rstrip())
        after = f"{e['epoch']}.{e['seq']}"
    state = call("GET", f"/v1/runs/{run['id']}")
    if state.get("status") in TERMINAL and not batch.get("items"):
        break
    time.sleep(2)
else:
    sys.exit("FAIL: the run did not end within 600 s")
pr = ((state.get("output") or {}).get("data") or {}).get("pull_request")
print(f"demo: run {state['status']}")
if state["status"] != "succeeded" or not pr:
    sys.exit("FAIL: no pull request")
print(f"demo: agent opened a pull request: {pr['url']} (branch {pr['branch']})")
PY
)
exec python3 -I -c "$program"
