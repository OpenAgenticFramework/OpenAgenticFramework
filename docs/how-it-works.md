---
title: How it works
nav_order: 4
---

# How it works

This page shows what runs in an install of release 0.1.0, how the pieces talk to each other, and
where the rest of the design takes it. For the full design overview, with every diagram, read
[How it fits together](overview/README.md).

## The idea in four rules

1. **Modules, not one big app.** The platform is split into eighteen modules, M01 to M18. Examples
   are identity, workspaces, the vault, providers, the run engine and workflows. Each module owns its
   own data, in its own database schema. A module never reads another module's tables. Modules talk
   only through their published [contracts](architecture/contracts/README.md).
2. **Repositories follow modules.** Each repository builds one or a few modules. `oaf-kernel` holds
   every contract as code: types, fakes and contract tests. So services depend on the kernel, never
   on each other's code. See [Components](components.md).
3. **One release pins everything.** This repository's `release.yaml` names the exact version and
   image digest of every piece. `compose.yaml` is generated from it. CI starts that exact set and
   tests it.
4. **Secrets stay in the vault.** Only `oaf-api` runs vault code and holds the master key. Other
   services get one service token each. Later, boxes get no long-lived secret at all.

## What runs today

`docker compose up` starts one-shot jobs and six long-running services, `postgres` among them. Two networks keep them
apart:

- `internal` has no route out to the internet;
- `edge` can reach out.

```mermaid
flowchart LR
  browser([Browser])

  subgraph edge[edge network]
    ui["ui<br/>oaf-ui<br/>:8080"]
  end

  subgraph both[on internal and edge]
    api["api<br/>oaf-api public API<br/>:8000"]
    runner["runner<br/>oaf-runner<br/>fixed address"]
  end

  subgraph internal[internal network, no route out]
    auth["auth<br/>oaf-api sign-in service<br/>:8001"]
    apii["api-internal<br/>oaf-api internal listener<br/>:9000"]
    pg[("postgres 16<br/>one schema per module")]
  end

  internet([Internet])

  browser -->|"pages"| ui
  browser -->|"/v1 calls"| api
  api -->|"/v1/auth/*, two-factor"| auth
  api -->|"/v1/operator/egress-allowlist"| runner
  auth -->|"service calls"| apii
  runner -->|"service calls"| apii
  api & auth & apii & runner --> pg
  runner -->|"allowlisted fetches only"| internet
```

| Service | Built from | What it does |
|---|---|---|
| `ui` | [oaf-ui](https://openagenticframework.github.io/oaf-ui/) | Serves the web app. The browser reads `config.json` to find the API. |
| `api` | [oaf-api](https://openagenticframework.github.io/oaf-api/) | The public `/v1` API and its gateway: checks each call and forwards sign-in calls to `auth` and allowlist calls to `runner`. Holds the master key. |
| `auth` | oaf-api, `oaf-auth` entry point | Sign-in, sessions, refresh tokens and two-factor, with its own database login. |
| `api-internal` | oaf-api, internal listener | Service-to-service calls, such as resolving a service token. Only on `internal`; never published. |
| `runner` | [oaf-runner](https://openagenticframework.github.io/oaf-runner/) | Today: `proxy_fetch`, every platform-side fetch of an address a user supplied, checked against an allowlist. Later: starts the boxes runs execute in. |
| `postgres` | PostgreSQL 16 | Every module's data, each in its own schema, under least-privilege roles. |

Only `api` and `ui` publish host ports. The one-shot jobs run before the services start:

| Job | What it does |
|---|---|
| `secrets-init` | Creates the secret volumes and the database superuser password, with tight file modes |
| `bootstrap` | Creates the database roles and one generated password file per login. It uses the superuser password for this run only; that password stays on its own volume |
| `migrate-api`, `migrate-runner` | Apply each module's database migrations (the API's chains after a static guard check) |
| `first-boot` | Registers one service token per service, creates the setup token and prints the setup link |

## First run, step by step

This is the path the release's end-to-end test drives in a real browser.

```mermaid
sequenceDiagram
  autonumber
  participant Op as Operator
  participant FB as first-boot
  participant B as Browser (ui)
  participant API as api
  participant Auth as auth
  participant V as Vault (in api)

  Op->>FB: docker compose up
  FB->>FB: register service tokens, create setup token
  FB-->>Op: setup link (in the log)
  Op->>B: open the link
  B->>API: GET /v1/setup (setup token)
  API-->>B: step 1 done
  B->>API: create first account
  API->>V: create master key + installation key
  B->>Auth: enrol two-factor (through api)
  B->>API: download master-key backup, upload it back
  B->>API: add and test an LLM provider
  B->>API: skip sign-in options (not settable yet)
  B->>API: finish setup
  API-->>B: setup closed, link now invalid
  B->>B: Home
```

The rules behind each step are in the [install and setup contract](architecture/contracts/M17-install-setup.md)
and the [vault contract](architecture/contracts/M03-vault.md).

## Where it goes next

Phase 1 is the foundation above. The next phases add the run engine and everything built on it:

```mermaid
flowchart LR
  trig["Triggers<br/>oaf-triggers"] --> orch
  api["api"] -->|"start a run"| orch["Orchestrator<br/>oaf-orchestrator"]
  orch -->|"start a box"| runner["Runner<br/>oaf-runner"]
  runner --> box["Box<br/>oaf-box + oaf-engines"]
  box -->|"LLM and tool calls"| broker["Broker and egress proxy<br/>in oaf-runner"]
  broker -->|"adds the secret"| out([LLM providers, tools])
  rr["Remote runner<br/>oaf-remote-runner"] -.->|"registers; boxes on your own machines"| runner
```

| Phase | Adds |
|---|---|
| 2: Run engine | Orchestrator, boxes, triggers, live logs, files |
| 3: Agents | Agent profiles, tools, engines, the guided builder |
| 4: Workflows | The canvas, the workflow interpreter, the live run view |
| 5: Outside doors | Webhooks, the MCP server, SDKs, installable app templates |
| 6: Software factory | Coding agents working with git, remote runners, Helm install |

The [roadmap](overview/roadmap.md) tracks each phase.

## Read more

- [How it fits together](overview/README.md): the full overview, including how a run flows.
- [Architecture](architecture/README.md): processes, storage, and the decision index.
- [Shared rules](architecture/rules.md) and [rulings](architecture/rulings.md).
- [Module contracts](architecture/contracts/README.md), M01 to M18.
