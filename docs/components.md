---
title: Components
nav_order: 5
---

# Components

OpenAgenticFramework is split into repositories. This one, the hub, holds the design, the
architecture, the contracts and the install. Each other public repository builds one or a few
modules and has its own documentation site. Click a name to go there. Dashed boxes and arrows are
planned and not public yet.

```mermaid
flowchart TB
  glue["OpenAgenticFramework (this hub)<br/>design, contracts, release.yaml, compose"]
  kernel["oaf-kernel<br/>contracts as code, shared rules"]

  api["oaf-api<br/>control plane"]
  ui["oaf-ui<br/>web UI"]
  runner["oaf-runner<br/>boxes, broker, egress"]
  orch["oaf-orchestrator<br/>runs and workflows"]
  trig["oaf-triggers<br/>webhooks, schedules"]
  boxr["oaf-box<br/>inside a box"]
  engines["oaf-engines<br/>agent engines"]
  rrunner["remote runner<br/>runner on your machines"]
  sdks["Python and TypeScript SDKs"]

  kernel --> api & runner & orch & trig & boxr & engines
  api -- "OpenAPI document" --> ui
  api -. planned .-> sdks
  runner -. planned .-> rrunner
  glue -- "pins versions and digests" --> api & ui & runner & orch & trig & boxr & engines

  classDef planned stroke-dasharray: 5 5
  class rrunner,sdks planned
```

## Public repositories

`release.yaml` on `main` pins a version of each of these. The version is the one pinned there.

| Repository | What it is | Modules | Version |
|---|---|---|---|
| [oaf-api](https://openagenticframework.github.io/oaf-api/) | The control plane: public API and gateway, sign-in service, vault, workspaces, providers, agents, workflows, audit, files, first boot and setup. One image, several entry points. | M01–M06, M08, M12–M15, M17, M18 | 0.8.4 |
| [oaf-ui](https://openagenticframework.github.io/oaf-ui/) | The web UI and its design system: setup, sign-in, Home, and every module's screens. | M16 and the screens of M06, M08, M14, M15, M17 | 0.2.14 |
| [oaf-runner](https://openagenticframework.github.io/oaf-runner/) | Starts each run's box on Docker, runs the broker and egress proxy, and makes outbound fetches through an allowlist. | M10 | 0.1.0 |
| [oaf-orchestrator](https://openagenticframework.github.io/oaf-orchestrator/) | Runs, retries, waiting, approvals and the workflow interpreter | M09 | 0.0.1 |
| [oaf-triggers](https://openagenticframework.github.io/oaf-triggers/) | Webhook, schedule, watcher and inbound-email triggers | M11 | 0.0.2 |
| [oaf-box](https://openagenticframework.github.io/oaf-box/) | What runs inside a box: the box agent, step executor and built-in tools | M09 step executor, M05 built-in tools | 0.3.1 |
| [oaf-engines](https://openagenticframework.github.io/oaf-engines/) | Agent engines: the minimal engine and coding-agent adapters | M07 | 0.4.0 |
| [oaf-kernel](https://openagenticframework.github.io/oaf-kernel/) | The shared library: every module's contract as types, fakes and contract tests, plus database access, internal calls and the shared rules. Used as a dependency, not run as a service. | Contracts as code | 0.8.0 |

## Planned

The design and contracts for these exist. They are not public yet and arrive in the phase shown.

| Piece | What it will be | Modules | Phase |
|---|---|---|---|
| Python SDK | Python client, generated from the public API | M12 | 5 |
| TypeScript SDK | TypeScript client, generated from the public API | M12 | 5 |
| Sample app | A small example app built on the SDK | — | 5 |
| Remote runner | The runner you install on your own machines | M10 | 6 |

## How they connect

- **Contracts first.** A module's interface is written in this hub's
  [contracts](architecture/contracts/README.md). Then `oaf-kernel` turns it into code. A repository
  never defines another module's interface.
- **Services call each other over internal HTTP**, with a service token each
  ([ADR 0020](architecture/adr/0020-internal-service-calls.md)). Inside one service, modules call
  each other in-process, through the same contracts.
- **The UI and the SDKs** are built against `oaf-api`'s OpenAPI document.
- **A release** pins one version of each piece, by image digest, in `release.yaml`
  ([ADR 0021](architecture/adr/0021-release-manifest-and-cross-repo-ci.md)).
