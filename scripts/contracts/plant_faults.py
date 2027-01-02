# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Plant one known fault per copy of the contracts directory and check each is caught.
Usage: python3 -I plant_faults.py [contracts-dir [walkthrough.md]]
       (defaults: docs/architecture/contracts, and the walkthrough beside it at ../overview/README.md).
A fault counts as caught only when the check it targets reports it (`FAIL [<check>]`) and the exit
code is non-zero. An `EXPECT` entry may be `"<tag>"`, or `("<tag>", "<substring>")` to require that
the reported line also contains that substring. The pair form is for a fault that a check could
report for more than one reason: a planted fault caught by the wrong rule is a negative control that
passes while the thing it guards is broken, which reads exactly like a working check. The three
`kind` faults use it, because every one of them could also trip that check's floors. Exits non-zero unless every fault is caught. A fault whose file is `@walkthrough`
is planted in a copy of the walkthrough instead of in the contracts directory.
A fault is `(file, old, new)` and replaces the first occurrence, or `(file, old, new, ALL)` and
replaces every one. Use ALL where the check reads "is this name anywhere in the contract": removing
one of several occurrences leaves the check satisfied by the rest, so the fault is planted and the
run still passes -- which reads exactly like a check that works."""
import sys, shutil, pathlib, subprocess, tempfile
src = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "docs/architecture/contracts"); sp = pathlib.Path(tempfile.mkdtemp(prefix="oaf-plant-"))
WALK = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else src.parent.parent / "overview" / "README.md"
WALKTHROUGH = "@walkthrough"
ALL = -1               # replace every occurrence, not the first
CHECK = str(pathlib.Path(__file__).resolve().parent / "check_contracts.py")
missed = []
# The check each planted fault must trip (the tag in its FAIL line).
EXPECT = {"expected": "expected", "mref": "mref", "events": "events", "payload": "payload",
          "allowlist": "allowlist", "amend": "amend", "amend-uncited": "amend", "definers": "definers",
          "definers-owner": "definers", "amend-r3": "amend", "definers-owner-r5": "definers",
          "amend-r5": "amend", "owner-def-m01": "owner_def", "owner-def-module": "owner_def",
          "owner-def-m09": "owner_def", "mref-r5": "mref",
          "walkthrough-name": "walkthrough", "walkthrough-unnamed": "walkthrough",
          "walkthrough-semicolon": "walkthrough",
          "identity-second-code": "identity", "identity-unswept": "identity",
          "identity-mapping-moved": "identity", "identity-exempt-two-codes": "identity",
          "identity-bare-code": "identity", "identity-duplicate-row": "identity",
          "identity-bare-key": "identity", "identity-status": "identity",
          "identity-second-table": "identity",
          "secondary-write": "secondary", "secondary-unknown-op": "secondary",
          "secondary-heading-moved": "secondary", "secondary-no-rule": "secondary",
          "secondary-not-on-behalf-of": "secondary", "secondary-unbound": "secondary",
          "secondary-m15-not-a-tool": "secondary",
          # Pinned to the rule each one is about, not just to the tag: making M12's kind cell
          # mixed also drops the full count to the floor, so "FAIL [kind]" alone would not say
          # which rule fired.
          "kind-full-and-draft": ("kind", "full and draft at once is not a kind"),
          "kind-draft-heading": ("kind", "this heading is marked draft or provisional"),
          "kind-provisional-name": ("kind", "names something provisional"),
          "kind-no-declaration": ("kind", "declare no Status, Kind or Owning phase row at all"),
          "kind-duplicate-row": ("kind", "twice"),
          # The label line and the signature match, both added in review round 2 because the
          # control set walked past the real thing they are for: "Phase 5 (draft):" sat in M12's
          # body through this whole issue, and M01 and the README declared one definer with two
          # signatures while check 7 reported no problem.
          "kind-draft-label": ("kind", "this label marks a part of the body draft or provisional"),
          "owner-def-signature": ("owner_def", "oaf.finish_delivery_job: one definer, more than one signature"),
          # The exception mechanism itself. An exception excuses one pair, not a name, and it has
          # to fall over when it stops applying; both are easy to build the other way round and
          # neither failure would show up anywhere.
          "sig-undeclared-overload": ("owner_def", "oaf.mint_restore_session: one definer, more than one signature"),
          "sig-prose-cannot-authorise": ("owner_def", "oaf.mint_restore_session: one definer, more than one signature"),
          "sig-third-form-outside-the-set": ("owner_def", "oaf.check_setup_token: the signatures written do not match its declared set"),
          "sig-declaration-deleted": ("owner_def", "oaf.check_setup_token: one definer, more than one signature"),
          "sig-declaration-authorises-nothing-written": ("owner_def", "oaf.check_setup_token: the signatures written do not match its declared set; authorised but written nowhere"),
          "sig-zero-arg-arity-is-guarded": ("owner_def", "oaf.dequeue_delivery_job: one definer, more than one signature"),
          "sig-superseded-marker-is-checked": ("owner_def",
              "oaf.mint_session(uuid, text, uuid, uuid, timestamptz, text) is declared superseded"),
          "sig-declaration-degraded-to-bare-parens": ("owner_def", "oaf.mint_restore_session: one definer, more than one signature"),
          "owner-def-index-signature": ("owner_def", "oaf.enqueue_webhook_delivery: one definer, more than one signature")}
faults = {
 "expected": ("M05-tools.md", "| `M01.authorize` |", "| `M01.authorize` (expected) |"),
 "mref": ("M11-triggers.md", "| `M03.verify_webhook_signature` |", "| `M03.verify_webhook_signatures` |"),
 "events": ("M10-runner.md", "`vault.secret.deleted`", "`vault.secret.removed`"),
 "payload": ("M03-vault.md", '`{secret_id, name, kind, what: "value" \\| "metadata"}`', '`{secret_id, name, kind}`'),
 "allowlist": ("README.md", "| `updateEgressAllowlist` | M10 |", "| `updateEgressAllowlistX` | M10 |"),
 "amend": ("M10-runner.md", "C66 (embedded IPv4", "C67 (embedded IPv4"),
 "amend-uncited": ("M10-runner.md", "C66 (embedded IPv4", "C42 (embedded IPv4"),
 "definers": ("M09-orchestrator.md", "| `oaf.enqueue_job()` |", "| `oaf.enqueue_job()`, `oaf.made_up_definer(uuid)` |"),
 # Anchor updated 2027-01-01 (glue#57): A95's execute list gained A18's owner, so the old anchor
 # stopped matching. The fault is the same one, stripping the owner and execute clause.
 "definers-owner": ("README.md", "| 95 | `oaf.mint_bound_job_credential(text, uuid)` (owned by M1's minting role; executable only by the owners of A39, A80 and A190, pinned", "| 95 | `oaf.mint_bound_job_credential(text, uuid)` (pinned"),
 "amend-r3": ("M11-triggers.md", "A95 and A97", "A95 and A100"),
 "definers-owner-r5": ("README.md", "| 105 | `oaf.revoke_firing_credentials(uuid)` (owned by M1's minting role; executable only by A100's owner;", "| 105 | `oaf.revoke_firing_credentials(uuid)` (pinned;"),
 "amend-r5": ("M11-triggers.md", "A105 (`oaf.revoke_firing_credentials(uuid)`", "A999 (`oaf.revoke_firing_credentials(uuid)`"),
 "owner-def-m01": ("M01-identity.md", "| **proposed (fix round 5; listed here in Task 12):** `oaf.revoke_firing_credentials(uuid)` |", "| **proposed (fix round 5; listed here in Task 12):** the firing-credential revoker |"),
 # Check 7 asks whether the owner's contract names the function ANYWHERE outside its Amendments
 # note, so this fault has to take every occurrence. M10 named it once until glue#42 gave
 # `oaf_runner_gateway` its `EXECUTE` grant and A183 its call, and a one-occurrence fault then
 # planted cleanly and was not caught.
 "owner-def-module": ("M10-runner.md", "`oaf.assign_remote_job(uuid)`", "the remote-job assignment definer", ALL),
 "owner-def-m09": ("M09-orchestrator.md", "| `oaf.queue_depth()` | platform health", "| `queue depth` | platform health"),
 "mref-r5": ("M18-files.md", "| `M03.create_file_key`, `M03.unwrap_file_key`", "| `M03.create_file_key_r5`, `M03.unwrap_file_key`"),
 # The walkthrough's sequence diagrams (Task 43): a name no contract has, and an arrow that names nothing.
 "walkthrough-name": (WALKTHROUGH, "M09.start_triggered_run \u2014 called inside the request",
                      "M09.start_triggered_runs \u2014 called inside the request"),
 "walkthrough-unnamed": (WALKTHROUGH, "  O->>RN: M10.stop_box \u2014 drain the broker, destroy the box and its network, revoke its broker token",
                         "  O->>RN: tear the box down and clean up after it"),
 # A `;` in a sequence diagram ends the statement: every name stays correct and the diagram stops
 # rendering. Three diagrams shipped broken that way before the check read for it.
 "walkthrough-semicolon": (WALKTHROUGH, "  O->>RN: M10.stop_box \u2014 drain the broker",
                           "  O->>RN: M10.stop_box \u2014 drain the broker; then"),
 # Identity refusals (OpenAgenticFramework#170): the mapping from "no such id" / "not yours" to one
 # code, stated once and repeated in two tables. Each fault is one of the ways it drifts.
 # A row that names a second identity-refusal code: the difference between the two IS the oracle.
 "identity-second-code": ("M02-tenancy.md",
     "| `suspendBuyerTenant` | `{reason?}` | `TenantState` | `tenant.not_parent`, `tenant.invalid_state` |",
     "| `suspendBuyerTenant` | `{reason?}` | `TenantState` | `tenant.not_parent`, `tenant.not_found`, `tenant.invalid_state` |"),
 # An operation that answers one of those codes and is in neither the mapping nor the exemptions:
 # the sweep, so the next one is not rediscovered the way these two were.
 "identity-unswept": ("M02-tenancy.md",
     "| `list_buyer_tenants` | `oaf-api` | `session`, `api_key` | no | \u2014 |",
     "| `list_buyer_tenants` | `oaf-api` | `session`, `api_key` | no | `tenant.not_parent` |"),
 # The heading moved, so the mapping is not read at all and every row passes on an empty answer sheet.
 "identity-mapping-moved": ("M02-tenancy.md",
     '### Identity refusals: one code for "not yours" and "no such id"',
     "### Identity refusal codes"),
 # An exempt row skips the mapping, never the one-code rule: two codes on it are the same oracle.
 "identity-exempt-two-codes": ("M02-tenancy.md",
     "| `setWorkspacePublisherStatus` | `{is_publisher}` | same row | `tenant.not_found`, `tenant.invalid_state` |",
     "| `setWorkspacePublisherStatus` | `{is_publisher}` | same row | `tenant.not_found`, `tenant.not_parent`, `tenant.invalid_state` |"),
 # A second code written without backticks: every backtick-reading rule would skip it.
 "identity-bare-code": ("M02-tenancy.md",
     "| `suspendBuyerTenant` | `{reason?}` | `TenantState` | `tenant.not_parent`, `tenant.invalid_state` |",
     "| `suspendBuyerTenant` | `{reason?}` | `TenantState` | `tenant.not_parent`, tenant.not_found, `tenant.invalid_state` |"),
 # A second row for one operation: the later, clean row would silently replace the one that names
 # two codes, so nothing else in the check sees the fault.
 "identity-duplicate-row": ("M02-tenancy.md",
     "| GET | `/v1/buyer-tenants/{buyer_id}` | `getBuyerTenant` | \u2014 | `TenantState` | `tenant.not_found` | `session`, `api_key` |\n",
     "| GET | `/v1/buyer-tenants/{buyer_id}` | `getBuyerTenant` | \u2014 | `TenantState` | `tenant.not_found`, `tenant.not_parent` | `session`, `api_key` |\n"
     "| GET | `/v1/buyer-tenants/{buyer_id}` | `getBuyerTenant` | \u2014 | `TenantState` | `tenant.not_found` | `session`, `api_key` |\n"),
 # An operationId without backticks is read as no operation, so its row is never swept.
 "identity-bare-key": ("M02-tenancy.md",
     "| GET | `/v1/buyer-tenants/{buyer_id}` | `getBuyerTenant` | \u2014 | `TenantState` | `tenant.not_found` | `session`, `api_key` |\n",
     "| GET | `/v1/buyer-tenants/{buyer_id}` | `getBuyerTenant` | \u2014 | `TenantState` | `tenant.not_found` | `session`, `api_key` |\n"
     "| GET | `/v1/buyer-tenants/{buyer_id}/y` | getBuyerY | \u2014 | `TenantState` | `tenant.not_parent` | `session` |\n"),
 # The mapping's status disagrees with section 5's row for the same code.
 "identity-status": ("M02-tenancy.md",
     "| `suspend_buyer` | `suspendBuyerTenant` | `tenant.not_parent` (403) |",
     "| `suspend_buyer` | `suspendBuyerTenant` | `tenant.not_parent` (404) |"),
 # A second HTTP table under the same header, later in the section: rows added out of sight.
 "identity-second-table": ("M02-tenancy.md",
     "\n### Identity refusals: one code for",
     "\n### More routes\n\n| Method | Path | `operationId` | Request | Response | Errors | Credential kinds |\n"
     "|---|---|---|---|---|---|---|\n"
     "| GET | `/v1/tenant/exports/{export_id}/parts` | `getTenantExportParts` | \u2014 | `X` | `tenant.export_not_found` | `session` |\n"
     "\n### Identity refusals: one code for"),
 # Secondary reads for an on-behalf-of run (OpenAgenticFramework#357): what the assistant is widened
 # to, per operation. Each fault is one of the ways that widening stops being what the table says.
 # A write in the reads column: admitted for the user, outside `allowed_operations` and outside the
 # one-approval-per-call gate, which is the whole of R12.
 "secondary-write": ("M08-workflows.md",
     "| `publishWorkflow` | `workflow.read`, `agent.read` |",
     "| `publishWorkflow` | `workflow.read`, `agent.publish` |"),
 # An operation the contract declares nowhere else: a renamed or deleted operation leaves a row that
 # widens a read for nothing, and the table's own first column must not be evidence of itself.
 "secondary-unknown-op": ("M06-agents.md",
     "| `startAgentTestRun` | `agent.read` |",
     "| `startAgentTestRunNow` | `agent.read` |"),
 # The heading moved, so the table is not read at all and every row passes on an empty answer sheet.
 "secondary-heading-moved": ("M09-orchestrator.md",
     "### Secondary reads for an on-behalf-of run",
     "### Reads beyond the target"),
 # The tables stay and the rule that admits them leaves step 1: dead text, and nothing in oaf-api
 # would admit a read the contracts promise.
 "secondary-no-rule": ("M01-identity.md",
     "**secondary reads** that operation names (`OperationReads`, section 2;",
     "**extra reads** that operation names (`OperationReads`, section 2;"),
 # A row whose operation no table admits to an on-behalf-of run: the widening cannot be reached, so
 # either the row or the kinds cell is wrong, and a reader cannot tell which without being told.
 "secondary-not-on-behalf-of": ("M08-workflows.md",
     "| session, api_key, run (on-behalf-of, after a confirmation) |\n| POST `/v1/workflows/{workflow_id}/stop`",
     "| session, api_key |\n| POST `/v1/workflows/{workflow_id}/stop`"),
 # A row bound to no declared target set: the read would reach any target the user can see, which is
 # the widening the binding exists to stop (round 1).
 "secondary-unbound": ("M09-orchestrator.md",
     "| `createPendingAction` | `workflow.read`, `agent.read` | `confirmed_target` |",
     "| `createPendingAction` | `workflow.read`, `agent.read` | `any_visible_target` |"),
 # M15 names an operation no tool of the assistant calls: a widening for a call the run never makes.
 "secondary-m15-not-a-tool": ("M15-meta-assistant.md",
     "| `getWorkflow` | `workflow.read` | `run_workflows` |",
     "| `listWorkflows` | `workflow.read` | `run_workflows` |"),
 # Contract kinds (glue#57): a contract the module map calls full that still says draft or
 # provisional. M12 said both from phase 0 to phase 5 and every other check passed it the whole
 # time, because they read names and none of them asks whether the text behind a name was written.
 # The kind cell claims two kinds at once, which is what M12's said.
 "kind-full-and-draft": ("README.md",
     "| M12 Outside doors | [M12-outside-doors.md](M12-outside-doors.md) | `oaf-api`, `oaf-sdk-python`, `oaf-sdk-typescript` | 1 (gateway); 5 (the rest) | full",
     "| M12 Outside doors | [M12-outside-doors.md](M12-outside-doors.md) | `oaf-api`, `oaf-sdk-python`, `oaf-sdk-typescript` | 1 (gateway); 5 (the rest) | full for phase 1; **draft** for phase 5 --"),
 # The map says full and one section of the contract is still marked draft: the shape that survives
 # a kind cell somebody remembered to update.
 "kind-draft-heading": ("M12-outside-doors.md",
     "### 2b. Outbound webhooks and the MCP server (phase 5)",
     "### 2b. Outbound webhooks and the MCP server (phase 5, draft)"),
 # A full contract that declares nothing at all. Rejecting only a header row that says the wrong
 # thing would make deleting the row the cheapest way to pass.
 "kind-no-declaration": ("M12-outside-doors.md",
     ("| **Status** | Full", "| **Owning phase** |"),
     ("| Status-was | Full", "| Owning-phase-was |")),
 # A duplicated module-map row. On a row count this inflates the total and hides a module that went
 # missing; the floor passes and the check reports nothing.
 "kind-duplicate-row": ("README.md",
     "| M12 Outside doors | [M12-outside-doors.md](M12-outside-doors.md)",
     "| M11 Triggers | [M11-triggers.md](M11-triggers.md) | `oaf-triggers` | 2 | full |\n| M12 Outside doors | [M12-outside-doors.md](M12-outside-doors.md)"),
 # A part of a full contract's body declared draft by a label: not a header row, not a heading, and
 # the exact line that survived this issue until round 2 found it.
 "kind-draft-label": ("M12-outside-doors.md", "\nPhase 5:\n", "\nPhase 5 (draft):\n"),
 # One definer, two signatures, in the two places that both declare it. Check 7 read this as a row
 # that exists and reported nothing.
 "owner-def-signature": ("M01-identity.md",
     "`oaf.finish_delivery_job(uuid, integer, text)`", "`oaf.finish_delivery_job(uuid, boolean)`", ALL),
 # A second signature nobody authorised: M02 spelling the superseded three-argument form again.
 # This is the ordinary shape of an un-propagated amendment, and it is the case three earlier
 # readings of this rule each failed to catch.
 "sig-undeclared-overload": ("M02-tenancy.md",
     "`oaf.mint_restore_session(uuid, text, uuid, uuid)`", "`oaf.mint_restore_session(uuid, text, uuid)`"),
 # The same disagreement with prose around it claiming, and then denying, that it is an overload.
 # Authorisation is data in README's declared sets; a sentence cannot grant it either way, which is
 # what the "overload of `X`" reading got wrong -- it was satisfied by "no longer an overload of".
 "sig-prose-cannot-authorise": ("M02-tenancy.md",
     ("`oaf.mint_restore_session(uuid, text, uuid, uuid)` | `oaf_auth` |",),
     ("`oaf.mint_restore_session(uuid, text, uuid)` | `oaf_auth` | the overload of "
      "`oaf.mint_restore_session(uuid, text, uuid, uuid)`, and no longer an overload of it,",)),
 # A third form of a name whose authorised set has two. The set is exact, so this fails even though
 # the name is legitimately spelt more than one way; a name-level marker would have waved it past.
 "sig-superseded-marker-is-checked": ("README.md",
  "- `oaf.mint_session(uuid, text, uuid)` (superseded) + `oaf.mint_session(uuid, text, uuid, uuid, timestamptz, text)`",
  "- `oaf.mint_session(uuid, text, uuid)` + `oaf.mint_session(uuid, text, uuid, uuid, timestamptz, text)` (superseded)"),
 # The marker flipped: the dead form called live, the live one superseded. `oaf.mint_session`
 # has no list A row, so the coherence rules there skip it and this passed in silence until a
 # contract still declaring a superseded form became a failure of its own.
 "sig-third-form-outside-the-set": ("README.md",
     "the purpose-taking overload of `oaf.check_setup_token(text)`",
     "the purpose-taking overload of `oaf.check_setup_token(uuid)`"),
 # The authorisation deleted. The two real forms must stop being excused the moment it goes.
 "sig-declaration-deleted": ("README.md",
     "- `oaf.check_setup_token(text)` + `oaf.check_setup_token(text, text)`\n", ""),
 # An authorisation that has gone stale: it names a signature the contracts no longer write. The
 # old exception table failed this way too, and it is the property worth keeping -- a declaration
 # left behind would otherwise sit there authorising the next misspelling.
 "sig-declaration-authorises-nothing-written": ("README.md",
     "+ `oaf.check_setup_token(text, text)`",
     "+ `oaf.check_setup_token(text, text)` + `oaf.check_setup_token(bytea)`"),
 # A definer that really does take no arguments, with its declaration corrupted to take one. Its
 # correct `()` declarations have to still be in the comparison for this to be caught, which is why
 # a bare `()` is read as a claim in a declaring cell and as shorthand only in prose.
 "sig-zero-arg-arity-is-guarded": ("README.md",
     "| 190 | `oaf.dequeue_delivery_job()`", "| 190 | `oaf.dequeue_delivery_job(uuid)`"),
 # The same rule from the other side: an authoritative signature degraded to a bare `()`. Ignoring
 # `()` everywhere would make this row simply vanish from the comparison instead of contradicting
 # the form M01 and M02 declare.
 "sig-declaration-degraded-to-bare-parens": ("README.md",
     "| 24 | `oaf.mint_restore_session(uuid, text, uuid, uuid)`", "| 24 | `oaf.mint_restore_session()`"),
 # A signature that disagrees only in the dependency index: list A and M01 agree, so comparing
 # those two says nothing about it.
 "owner-def-index-signature": ("README.md",
     "definers `oaf.enqueue_webhook_delivery(uuid, text, text)`",
     "definers `oaf.enqueue_webhook_delivery(uuid, text)`"),
 # An operation name nobody settled, in a contract that calls itself full. The names in M12's OAuth
 # table were "provisional" for five phases and a reader had no way to know which were safe to use.
 "kind-provisional-name": ("M12-outside-doors.md",
     "| `POST /v1/oauth/revocation` | `revokeOAuthToken` | RFC 7009 | unchanged |",
     "| `POST /v1/oauth/revocation` | `revokeOAuthToken` (name provisional) | RFC 7009 | unchanged |"),
}
assert set(EXPECT) == set(faults), "every planted fault needs its expected check"
if not (src / "README.md").exists():
    sys.exit(f"no contracts directory at {src}")
if not WALK.is_file():
    sys.exit(f"no walkthrough at {WALK}")
for name, fault in faults.items():
    f, old, new = fault[:3]
    times = fault[3] if len(fault) > 3 else 1
    d = sp / f"plant-{name}"
    if d.exists(): shutil.rmtree(d)
    shutil.copytree(src, d)
    w = sp / f"walk-{name}.md"
    w.write_text(WALK.read_text())
    p = w if f == WALKTHROUGH else d / f
    s = p.read_text()
    # `old` and `new` may be tuples of the same length: one fault, several edits, for a hole that
    # only opens when more than one line goes. A full contract declares its kind in up to three
    # header rows, so deleting one proves nothing.
    pairs = list(zip(old, new)) if isinstance(old, tuple) else [(old, new)]
    for o, n in pairs:
        assert s.count(o) >= 1, (name, "anchor missing", o[:60])
        s = s.replace(o, n) if times == ALL else s.replace(o, n, times)
    p.write_text(s)
    r = subprocess.run([sys.executable, "-I", CHECK, str(d), str(w)], capture_output=True, text=True)
    fl = [l for l in r.stdout.splitlines() if l.startswith("FAIL")]
    print(f"{name:20} exit={r.returncode} {fl[:2]}")
    want = EXPECT[name]
    tag, want_text = want if isinstance(want, tuple) else (want, "")
    hit = [l for l in fl if l.startswith(f"FAIL [{tag}]") and want_text in l]
    if r.returncode == 0 or not hit:
        missed.append(name)
    shutil.rmtree(d); w.unlink()
shutil.rmtree(sp)
print(f"missed: {missed}") if missed else None
print(f"planted faults: {len(faults) - len(missed)} of {len(faults)} caught")
sys.exit(1 if missed else 0)
