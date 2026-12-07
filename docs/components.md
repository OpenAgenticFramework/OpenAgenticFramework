---
title: Components
nav_order: 5
---

# Components

OpenAgenticFramework is thirteen repositories. This one, the hub, holds the design, the
architecture, the contracts and the install. Each other repository builds one or a few modules and
has its own documentation site. Click a name to go there. Dashed boxes and arrows are planned.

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
  rrunner["oaf-remote-runner<br/>runner on your machines"]
  sdkpy["oaf-sdk-python"]
  sdkts["oaf-sdk-typescript"]
  sample["oaf-sample-app"]

  kernel --> api & runner
  kernel -. planned .-> orch & trig & boxr & engines & rrunner
  api -- "OpenAPI document" --> ui
  api -. planned .-> sdkpy & sdkts
  sdkts -. planned .-> sample
  glue -- "pins versions and digests" --> api & ui & runner

  classDef planned stroke-dasharray: 5 5
  class orch,trig,boxr,engines,rrunner,sdkpy,sdkts,sample planned
```

## Built and released

These are in release 0.1.0.

| Repository | What it is | Modules | Version |
|---|---|---|---|
| [oaf-api](https://openagenticframework.github.io/oaf-api/) | The control plane: public API and gateway, sign-in service, vault, workspaces, providers, audit, first boot and setup. One image, several entry points. | Built: M01–M04, M12, M13, M17 (M18 placeholders). Planned: M05, M06, M08, M14, M15, M18 | 0.3.2 |
| [oaf-ui](https://openagenticframework.github.io/oaf-ui/) | The web UI and its design system: setup, sign-in, Home, and every module's screens as they land. | M16 | 0.1.2 |
| [oaf-runner](https://openagenticframework.github.io/oaf-runner/) | Outbound fetches through an allowlist today. Later, it starts boxes on Docker or Kubernetes, runs the broker and egress proxy, and registers remote runners. | M10 | 0.1.0 |
| [oaf-kernel](https://openagenticframework.github.io/oaf-kernel/) | The shared library: every module's contract as types, fakes and contract tests, plus database access, internal calls and the shared rules. Used as a dependency, not run as a service. | Contracts as code so far: M01–M04, M09, M10, M12, M13, M17. The rest as their phases open | 0.3.0 |

## Planned

The design and contracts for these exist. Their code arrives in the phase shown.

| Repository | What it will be | Modules | Phase |
|---|---|---|---|
| [oaf-orchestrator](https://openagenticframework.github.io/oaf-orchestrator/) | Runs, retries, waiting, approvals and the workflow interpreter | M09 | 2 |
| [oaf-triggers](https://openagenticframework.github.io/oaf-triggers/) | Webhook, schedule, watcher and inbound-email triggers | M11 | 2 |
| [oaf-box](https://openagenticframework.github.io/oaf-box/) | What runs inside a box: the box agent, step executor and built-in tools | M09 step executor, M05 built-in tools | 2–4 |
| [oaf-engines](https://openagenticframework.github.io/oaf-engines/) | Agent engines: the minimal engine and coding-agent adapters | M07 | 3 |
| [oaf-sdk-python](https://openagenticframework.github.io/oaf-sdk-python/) | Python SDK, generated from the public API | M12 | 5 |
| [oaf-sdk-typescript](https://openagenticframework.github.io/oaf-sdk-typescript/) | TypeScript SDK, generated from the public API | M12 | 5 |
| [oaf-sample-app](https://openagenticframework.github.io/oaf-sample-app/) | A small example app built on the SDK | — | 5 |
| [oaf-remote-runner](https://openagenticframework.github.io/oaf-remote-runner/) | The runner you install on your own machines | M10 | 6 |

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
