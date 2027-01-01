# Roadmap

Six build phases after phase 0 (architecture, done). **Each phase ends in a review before the next
starts** (design 9). Each phase has an **epic** issue in this repository that lists every task issue,
in every repository, with its state.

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
> 2026-11-15 and 2026-12-05); phases 5 and 6 are open. The table below is the older snapshot.

> **State on 2026-12-31:** the table below is out of date and the Epic links do not work. The
> Phase 1 to 6 milestones are closed and hold no issues; the work moved to named milestones.
> Counts today: Connect OAF to your apps 22 closed and 51 open, Autonomous Software Factory
> 0 of 19, Run on Kubernetes 0 of 12. Issues #56 to #61 were created on 2026-12-08 and are
> ordinary tickets, not the epics this table links to.
>
> Phase 5 has no order written in its issues: 5 of the 51 carry a `Starts after` line. Two
> contract tasks gate the rest, and say so themselves: #57 for outbound webhooks, MCP and the
> SDKs, #42 for the remote runner.

| Phase | Epic | Plan | Tasks | State |
|---|---|---|---|---|
| 0 Architecture | — | not published | done | closed 2026-10-29 |
| 1 Foundation | [#56](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/56) | not published | 47 on the epic, counted 2026-11-02 (35 planned, the rest added by the audit and since) | **open**: waves 0 and 1 merged, wave 2 in progress; 21 closed and 26 open on 2026-11-02 |
| 2 Run engine | [#57](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/57) | not published | 41 | planned |
| 3 Agents | [#58](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/58) | not published | 55 | planned |
| 4 Workflows | [#59](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/59) | not published | 42 | planned |
| 5 Outside doors | [#60](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/60) | not published | 38 | planned |
| 6 Software factory | [#61](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/61) | not published | 38 | planned |

**The counts move.** Phase 1's figures are a count taken from the forge on 2026-11-02; four tickets
were added that same day. The epic is the live list, this table is a snapshot, and the epic's own
checkboxes are what a reader should trust on the day. Whoever edits a row says when it was counted.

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
