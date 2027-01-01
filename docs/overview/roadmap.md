# Roadmap

Six build phases after phase 0 (architecture, done). **Each phase ends in a review before the next
starts** (design 9). Each phase was meant to have an **epic** issue in this repository listing every
task issue, in every repository, with its state. None exists today, so a phase's live list is its
**milestone**, linked in the table below.

```mermaid
flowchart LR
  P0[Phase 0<br/>Architecture<br/>done] --> P1[Phase 1<br/>Foundation<br/>identity, tenancy, vault,<br/>providers, audit, API, UI shell, setup]
  P1 --> P2[Phase 2<br/>Run engine<br/>orchestrator, runner, triggers,<br/>files, events, pending actions]
  P2 --> P3[Phase 3<br/>Agents<br/>tools, connections, engines,<br/>meta assistant]
  P3 --> P4[Phase 4<br/>Workflows<br/>canvas, nodes, expressions,<br/>approvals, code node]
  P4 --> P5[Phase 5<br/>Outside doors<br/>webhooks, MCP, SDKs,<br/>templates, installations]
  P5 --> P6[Phase 6<br/>Software factory<br/>git workspaces, remote runners,<br/>Kubernetes on DigitalOcean]
```

> **Amended 2026-12-04 ([#589](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/589)):** remote
> runners are part of the MVP and are built in Phase 5; Phase 6 keeps git workspaces, the factory and
> Kubernetes.

> **State on 2026-12-06:** phases 1 to 4 are closed (their epics, #56 to #59, closed between
> 2026-11-15 and 2026-12-05); phases 5 and 6 are open.

> **Updated 2026-12-31.** The table now links milestones instead of epics, and its State column was
> refreshed. The old Epic links pointed at #56 to #61, which were created on 2026-12-08 and are
> ordinary tickets, so they were never the epics this page described. Nothing in the organisation is
> a phase epic now, so "the epic is the live list" below no longer has a referent; the milestone is.
>
> Phase 5 has no order written in its issues either: 5 of its 51 carry a `Starts after` line. Two
> contract tasks gate the rest, and say so themselves: #57 for outbound webhooks, MCP and the
> SDKs, #42 for the remote runner.

| Phase | Milestone | Plan | Planned tasks | State on 2026-12-31 |
|---|---|---|---|---|
| 0 Architecture | — | not published | done | closed 2026-10-29 |
| 1 Foundation | — | not published | 47 | closed |
| 2 Run engine | — | not published | 41 | closed |
| 3 Agents | — | not published | 55 | closed |
| 4 Workflows | — | not published | 42 | closed |
| 5 Outside doors | [Connect OAF to your apps](https://github.com/search?q=org%3AOpenAgenticFramework+is%3Aissue+is%3Aopen+milestone%3A%22Connect+OAF+to+your+apps%22) | not published | 38 | open, 22 closed and 51 open |
| 6 Software factory | [Autonomous Software Factory](https://github.com/search?q=org%3AOpenAgenticFramework+is%3Aissue+is%3Aopen+milestone%3A%22Autonomous+Software+Factory%22), [Run on Kubernetes](https://github.com/search?q=org%3AOpenAgenticFramework+is%3Aissue+is%3Aopen+milestone%3A%22Run+on+Kubernetes%22) | not published | 38 | open, 0 closed and 31 open |

The Milestone column links to an organisation-wide search, because a milestone exists separately in
each repository and its own page shows only that repository's share. Phases 1 to 4 have no live
milestone: theirs are closed and hold no issues.

**The counts move.** Phase 1's figures are a count taken from the forge on 2026-11-02; four tickets
were added that same day. The milestone is the live list and this table is a snapshot, so open the
milestone search rather than trusting a number here. Whoever edits a row says when it was counted.

## How a phase runs

```mermaid
flowchart TB
  open[Phase opens:<br/>epic says 'open'] --> t0[Task 0: finish this phase's<br/>contract amendments in the glue repo]
  t0 --> fakes[Kernel tasks: contract types,<br/>fakes and suites; kernel tag]
  fakes --> par[Service tasks in parallel,<br/>one repository each,<br/>each against the fakes]
  par --> real[Contract suites re-run against<br/>the real implementations]
  real --> exit[Exit-run task in the glue repo:<br/>every exit line shown working]
  exit --> review[Phase review]
  review --> next[Next phase opens]
```

- **A task is one pull request in one repository.** Its issue is a complete guide; its **Starts after**
  line lists the issues that must be merged first.
- **Contracts change only in Task 0** of a phase (or as a reviewed design change), never inside a
  feature pull request.
- **Kernel tags** rise through the phases: phase 1 ends at `v0.4.0`, phase 2 at `v0.5.0`, phase 3 at
  `v0.6.0`, phase 4 at `v0.8.0`, phase 5 at `v0.9.0`, phase 6 at `v0.11.0` (`v0.12.0` if its Task 4e runs).

## What needs a maintainer

Every decision only a maintainer can make, and every maintainer action, is tracked as an issue labelled
`needs:human` in this repository.
The reasoning for each is in [`decisions.md`](decisions.md), with the contract amendments the plans
assume and the values they propose.
