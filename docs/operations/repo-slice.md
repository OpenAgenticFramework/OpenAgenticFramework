# Letting an agent open pull requests on a GitHub repository

From slice 2 an agent can work on one GitHub repository: it clones it into its sealed box, changes
files with the built-in tools, and opens a pull request. The GitHub credential is a fine-grained
token that the platform keeps in its vault. The token never enters the box; the broker adds it to
each request on the way out, and only for the two routes the connection allows.

## 1. Create a fine-grained token

On GitHub, under **Settings, Developer settings, Personal access tokens, Fine-grained tokens**:

- **Repository access:** *Only select repositories*, and pick exactly **one** repository. A
  connection names one repository, and the broker refuses any other path, but the token should not
  reach more than the connection does.
- **Repository permissions:** *Contents*: **Read and write**; *Pull requests*: **Read and write**;
  *Metadata*: **Read-only** (GitHub adds it). Nothing else.
- **Expiration:** set one. A fine-grained token can live up to a year and acts as the person who
  made it, so a short expiry limits what a leaked vault could do. Make a new token and a new
  connection before it expires.

Copy the token once, straight into the request below. Do not paste it into a file, a chat or a
ticket.

## 2. Let the platform reach GitHub

The broker reaches `api.github.com` and `github.com` on port 443. Both are public addresses, so
the operator egress allowlist needs no entry for them. If your network sends outbound traffic
through its own allowlist or proxy, admit those two names there.

The AI provider needs an entry if it is on a private address, **or if its name resolves to any
IPv6 address**: an IPv6 destination needs an entry even when it is public. Hosted providers behind
dual-stack networks do, `api.openai.com` among them, and without the entry adding the provider
answers `provider.unreachable`. Admit the host by name, for route kinds `key_test` and `provider`:

```json
{"target": "api.openai.com", "port": 443, "tenants": ["<tenant id>"],
 "route_kinds": ["key_test", "provider"], "reason": "OpenAI"}
```

## 3. Add the connection

```bash
curl -sS -X POST "$API/v1/connections" \
  -H "Authorization: Bearer $SESSION" -H "Content-Type: application/json" \
  --data-binary @- <<'EOF'
{"kind": "github_token", "name": "demo repo",
 "settings": {"repository": "owner/name"},
 "secret": {"token": "<paste the token here>"}}
EOF
```

The answer is the connection (`conn_...`) with status `untested`; neither it nor any later read
carries the token. `scripts/demo_repo_slice.sh` makes this call and the rest of the demo, reading
the token from standard input.

## 4. Give an agent the tools

An agent that works on the repository has the engine `minimal` version `0.2.0`, the engine setting
`git: {connection_id: "conn_...", base_ref: "main"}`, and the tools `files.list`, `files.read`,
`files.write` and `git.open_pull_request`. The last one acts outside the box. Publishing admits the
tool with either `approval_off` value (2026-11-20, OpenAgenticFramework#389). A run in this slice
reaches the approval gate: the minimal engine sends each write/act tool use through M09
`beginOperation`, which reads the per-tool settings frozen with the published version
(OpenAgenticFramework#399). There `false` always asks for an approval, and `true` skips it only
while the run has seen no untrusted input. Once the run reads this repository with `files.read`, M09
marks the run untrusted, and from then on `approval_off: true` skips the approval just when the tool's
`safe_after_untrusted` is `true` as well (design 6.5). So for a pull request opened unattended, set
both to `true` on `git.open_pull_request`, as `scripts/demo_repo_slice.sh` does. Leave either one
`false` and the run stops at that tool use until a person approves it. The values are frozen with
the version: publish the agent again to change them.

Each run works on its own branch, `oaf/run-<the 32 hex characters of the run id>` (slice 2 used the
last 8 until oaf-kernel v0.7.0), and that is the only
ref the broker lets the run push. Pushes to the default branch or to another run's branch, ref
deletions, and every GitHub API call other than listing and opening pull requests are refused by
the broker before GitHub is asked.

## 5. Optional hardening on GitHub

The platform does not rely on it, and does not check it, but a repository ruleset adds a second
line on GitHub's side:

- on the default branch: require a pull request before merging, and block force pushes and
  deletion;
- on `oaf/**`: block deletion.

## What this does not cover yet

No usage or spend is recorded for these runs, and nothing asks a person before the pull request is
opened. A token owner's identity appears on every pull request; a GitHub App with short-lived
tokens replaces the fine-grained token in a later phase.
