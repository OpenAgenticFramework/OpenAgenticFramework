# The factory driver (slice 4)

The factory driver turns a labelled GitHub issue into two agent runs: an **implementer** that changes
the repository and opens a pull request, then a **reviewer** that reads that pull request and posts a
review. It is a small standard-library Python process that runs beside the stack. It uses only the
OAF public API (with an API key) and the GitHub REST API (with its own token).

It is temporary. Phase 6 replaces it with the webhook trigger, the factory workflow, the GitHub App
and minted tokens (the slices 3–4 plan, section 2.4, in the maintainers' private notes, not published). The agents
and tools you set up for it carry over unchanged.

## Before you start

1. **Two published agents** in your workspace. Both use engine `minimal` with the `git` setting on a
   `github_token` connection to the repository.
   - The implementer has `files.list`, `files.read`, `files.write` and `git.open_pull_request`.
   - The reviewer has `files.list`, `files.read`, `github.get_pull_request_files` and
     `github.post_pull_request_review`.
   - Set `approval_off: true` and `safe_after_untrusted: true` on the write tools
     (`git.open_pull_request` and `github.post_pull_request_review`). Publish admits either value,
     but each run reaches the approval gate (OpenAgenticFramework#399): both runs start untrusted
     and read the repository, so `approval_off: true` alone still asks for an approval, and the
     run waits for a person at that tool use. The settings are frozen with the version, so
     publish the agent again to change them (operator guide, *Give an agent the tools*).
2. **An API key** for the workspace (`POST /v1/api-keys`). Pick its scope: it needs to read agents
   and to start and read runs.
3. **A GitHub token for the driver alone.** It needs, on that one repository: `issues: write` (labels
   and comments), `pull_requests: read`, and `metadata: read` (collaborator permissions). The driver
   never pushes and never merges. Keep it separate from the token inside the `github_token`
   connection.
4. **The four labels** on the repository: `oaf:build`, `oaf:building`, `oaf:reviewed` and
   `oaf:failed`. GitHub creates a missing label the first time the driver adds it, but create
   `oaf:build` yourself so maintainers can apply it.

## The settings file

A JSON object. The driver refuses to start unless the file is a regular file (not a symbolic link),
owned by the user running the driver, with no permission for group or others: `chmod 600`.

```json
{
  "oaf_url": "http://127.0.0.1:8080",
  "ui_url": "http://127.0.0.1:3000",
  "api_key": "<the workspace API key>",
  "implementer_agent_id": "agt_<32 hex>",
  "reviewer_agent_id": "agt_<32 hex>",
  "repository": "owner/name",
  "github_token": "<the driver's own GitHub token>",
  "poll_interval_s": 30,
  "http_timeout_s": 30
}
```

| Setting | Required | Meaning |
|---|---|---|
| `oaf_url` | yes | The API's base URL. `https://`, or `http://` to a loopback host only. |
| `api_key` | yes | Sent as `Authorization: Bearer <key>` to `oaf_url` and nowhere else. |
| `implementer_agent_id`, `reviewer_agent_id` | yes | Two different agents. Each run uses the agent's current published version, recorded on the claim before the run starts. |
| `repository` | yes | `owner/name`. One driver serves one repository. |
| `github_token` | yes | Sent only to `github_api_url`. |
| `ui_url` | no | The UI's base URL, for run links in the issue comments. Defaults to `oaf_url`. |
| `github_api_url` | no | Defaults to `https://api.github.com`. |
| `poll_interval_s` | no | Seconds between passes, 1 to 3600. Default 30. |
| `http_timeout_s` | no | Timeout of every HTTP request, 0.1 to 120. Default 30. |
| `lock_dir` | no | Where the per-repository lock lives. Default `~/.oaf-factory/locks`. |

An unknown setting is an error, so a typo cannot silently fall back to a default.

## Running it

From the repository root:

```bash
chmod 600 driver.json
python3 -m factory.driver --settings driver.json          # runs until stopped
python3 -m factory.driver --settings driver.json --once   # one pass, then exit
```

It logs to standard error. Exit codes: `0` stopped, `2` the settings file is unsafe or invalid, `3`
another driver holds this repository's lock, `4` a `--once` pass failed.

**One driver per repository.** The driver takes an exclusive lock on
`<lock_dir>/<owner>__<name>.lock` (default `~/.oaf-factory/locks`), with the name lowercased because
GitHub names are case-insensitive. It refuses to start if another driver holds that lock. The lock is
keyed by the repository, not by the settings file, so two settings files for one repository exclude
each other.

**Every driver on a host must share one `lock_dir`.** Overriding `lock_dir` for one driver gives it
another lock file, and the lock then does not exclude it. The lock is also local to one host: running
a second driver for the same repository on another host is unsupported and can start runs twice.

## What it does

Each pass reads every page of the repository's open issues labelled `oaf:build`, and of those
labelled `oaf:building`. Results that are pull requests are skipped.

1. **Authorize.** For an issue labelled `oaf:build` with no claim in progress, the driver reads every
   page of the issue's events. It takes the latest `labeled` event for `oaf:build`, provided no
   later `unlabeled` event for that label follows it. The account that applied it must have `write`,
   `maintain` or `admin` permission on the repository. If the account is a reader, a stranger or
   deleted, or if the events or the permission cannot be read, the driver refuses the issue. A list
   page holding an entry that is not an object counts as not read. So does an event missing a field
   the check reads: its id, its kind, the label's name, or its actor's login (a deleted account,
   `actor: null`, is readable as nobody). On a refusal it comments why, adds `oaf:failed`, then removes
   `oaf:build`, and starts nothing. On an issue whose last attempt already ended, a refusal only
   comments and removes the stray `oaf:build`; it does not add `oaf:failed` beside `oaf:reviewed`. An issue whose title or body contains
   the driver's API key or GitHub token is refused the same way. The comment names no secret and quotes
   nothing, and the text is never copied into a claim or a run. Rotate that credential.
2. **Claim.** The driver writes a *claim comment* on the issue. Before the first run starts, right
   after the claim or on recovery after a crash, it reads the issue's events again. If the authorizing
   event is gone, or if anyone other than the driver's own account labelled or unlabelled `oaf:build`
   after it, the driver marks the claim `void` and starts nothing. It then removes `oaf:building` if it
   had set it, and any new application gets its own check. If a start request from before a crash
   did reach the API, that run carries on untracked, and the operator cancels it. Otherwise the driver
   swaps the labels: it **adds** `oaf:building` first, then removes `oaf:build`,
   so the issue always carries one of the two. The claim records a fresh claim id, the attempt number, the stage, the id of the
   `labeled` event that authorized it, the time the stage was recorded, and the stage's **whole
   `startRun` body**: the agent id and version, the input with the issue's title and body as they were
   at that moment, and `untrusted_input: true`. If the claim
   would not fit in one comment (65,536 characters, counted with room for both runs' inputs), the
   driver comments why, sets `oaf:failed` and starts nothing. It never truncates the issue.
3. **Implement.** It starts the implementer with `untrusted_input: true` in the `startRun` body and
   this input:

   ```json
   {"message": "...", "issue": {"number": 1, "title": "...", "body": "...", "url": "..."},
    "factory": {"repository": "owner/name", "issue": 1, "stage": "implement", "claim_id": "<32 hex>"}}
   ```

   It then records the run id on the claim.
4. **Find the pull request.** When the run succeeds, the driver takes the pull request number from the
   run's **first** successful `run.tool_call.completed` event for `git.open_pull_request`. Later calls
   return the same pull request and are not consulted. It then asks GitHub
   whether that pull request is open, in this repository, from the run's own branch
   (`oaf/run-<run id>`). If not, the attempt fails.
5. **Review.** It records the stage `review` and the reviewer's whole `startRun` body (the same input
   plus `"pull_request": {"number": N}`) on the claim, then starts the reviewer.
6. **Verdict.** The driver reads the review (`review_id`, `verdict`, `html_url`) only from the reviewer
   run's own `github.post_pull_request_review` event, and only if that event's input names pull
   request N. It never reads GitHub's list of reviews. The result is `oaf:reviewed` only when the run
   **succeeded and** posted a review. A run that succeeded with no review has the verdict `none` and
   fails. A run that failed, even after posting, fails too, and the final comment links the review it
   posted.
7. **Finish.** It comments on the issue with both run links, the pull request, the verdict and the
   review link. It then sets `oaf:reviewed`, or `oaf:failed` with the reason. A failed or cancelled
   implementer means no reviewer run.

To run an issue again, apply `oaf:build` again after it shows `oaf:reviewed` or `oaf:failed`. The
same permission check applies, and the driver records the new claim as the next attempt. Only an
application **newer** than the event where the driver set the last attempt's outcome label counts.
The driver records that event's id on the claim, and derives it from the events if the record was lost
to a crash. An application made while the last attempt was still finishing is removed and ignored.

## Restarts and retries

The driver keeps no state of its own: everything is on the issue, in the claim comment. A restarted
driver finds an interrupted claim through `oaf:building` (or through `oaf:build` if it stopped before
the label swap) and carries on from the recorded stage.

**It never starts a run twice.** Every `startRun` carries `Idempotency-Key: <claim id>:<stage>` and
the `startRun` body recorded on the claim, byte for byte. Recovery replays that record and never reads the
issue again. A request that timed out and is retried, or that is replayed after a restart, therefore
returns the run the first request created. A body that differs under a used key is
`run.idempotency_conflict`, and the driver marks the attempt failed rather than start another.

The API keeps a key for 24 hours. A claim whose stage has no recorded run is therefore handled by the
time since that stage was recorded:

- **Under 23 hours, and not negative:** it replays the start under the same key. A negative age means
  the clock moved back and is treated as outside the window. The missing hour covers a
  disagreement between the driver's clock and the API's.
- **23 hours or more, or the time cannot be read:** it does not start anything. It lists the
  agent's runs started since the stage was recorded (less an hour) and reads each one, looking for
  the run whose `input.factory` carries this claim id and stage. One match is adopted. With none,
  the claim ends `oaf:failed` with a comment.

The adoption search filters on `started_after`, so a run still queued after 23 hours is not found.
The claim then fails, and the operator can cancel that run.

This relies on the API honouring the key (M09 `startRun`, S30-3). Against an API that ignored it, a
retried start could create a second run, and that is not supported.

## What it protects, and what it does not

It protects:

- **Who may trigger.** Only the current application of `oaf:build` by a writer starts anything, and
  the driver fails closed on anything it cannot read in full.
- **The claim's scope.** Once claimed, later changes to `oaf:build` do nothing to that attempt. A
  writer authorizes "build this issue", not its wording: the text is recorded at claim time, and
  later edits do not reach the runs.
- **Forged state.** Only comments written by the driver's own GitHub account count as claims.
- **The credentials.** The settings file must be `0600`. Each credential is sent only to its own
  host; redirects are refused and a pagination link to another host is refused. Neither credential
  is ever logged or written to the issue or to a run's input.

It does not protect:

- **Against a hostile issue body steering the agents.** The issue's text is untrusted input. The
  limits are the platform's: the connection reaches one repository, pushes go only to the run's own
  branch with no deletes, the reviewer is a second agent, and a human merges. The residual risk is a
  misleading pull request or review text.
- **Against a misleading review.** One token both opens and reviews, so the review is always a
  `COMMENT` with the verdict on its first line. It is not a GitHub approval.
- **Against two drivers on two hosts.** See the lock above.
- **Issues you close or unlabel mid-claim.** The driver only reads open issues labelled `oaf:build`
  or `oaf:building`. Closing the issue or removing `oaf:building` stops the driver following that
  claim; a run already started carries on to its end.

## Rulings

Recorded here and in the pull request that added the driver (OpenAgenticFramework#268):

1. **Untrusted marking.** Both runs start with `untrusted_input: true` (M09, S30-3). The API needs
   oaf-orchestrator with S33. An older API refuses the field, so the driver needs S33 deployed.
   The approval gate reads the flag, so from the start a write tool runs unattended just when both
   of its approval settings are on (*Before you start*; design 6.5, OpenAgenticFramework#399).
2. **The replay window is counted per stage**, from when the stage was recorded on the claim, not
   from the claim's creation. The reviewer's key is first used when the review stage starts, which can
   be long after the claim if the implementer runs long.
3. **Error codes and redaction.** An error code from the API is used only if it is shaped like one
   (`run.idempotency_conflict`, at most 64 characters), and otherwise reads `unknown`. Every text the
   driver writes passes the same redaction as its logs: log lines, claim comments, issue comments and
   exception messages.
3b. **The pull request is checked on GitHub.** A run's events come from the box. So before starting
   the reviewer, the driver confirms the reported pull request is open, in the repository, and from
   the run's own branch. Both branch forms are accepted until the release pins them together:
   `oaf/run-<32 hex>` (kernel v0.7.0) and slice 2's `oaf/run-<last 8 hex>`.
4. **A refusal is terminal.** A refused `oaf:build` gets one comment and `oaf:failed`, and then
   loses `oaf:build`, so the refusal is not repeated on every pass. Every label change adds the new
   label before it removes the old one.
