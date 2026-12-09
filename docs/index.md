---
title: Home
nav_order: 1
---

# OpenAgenticFramework

**Build, ship, and own your AI agents and workflows across local, remote, or hybrid setups, with any model and zero vendor lock-in.**

Open Agentic Framework (OAF) is a fully open-source platform infrastructure for designing, testing,
and running AI solutions such as agents and workflows at scale. It gives you the same foundation
industry leaders sell, with the freedom to use, serve, and monetize what you build. Develop on OAF
cloud services and deploy to your own remote runners, whether in the cloud, fully on-premises, or
both.

## Our mission

**Built together. Deploy unlocked. Expand unlimited.**

- **Built together:** open source, shaped in the open by the people who use it.
- **Deploy unlocked:** run it on any machine, any cloud, with any AI model, and move whenever you
  want.
- **Expand unlimited:** no caps on agents, runs or customers; grow as far as your own machines take
  you.

## The problem we solve

AI agents can now do real work: read your email, research leads, write reports, update your
systems. But putting them to work for real is hard:

- **You get locked in.** Most agent tools tie you to one company's cloud, one AI model and one
  bill. Moving later means starting over.
- **You get boxed in.** Hosted tools decide where your agents run, how long a job may take, what it
  may reach and what it costs. Your data passes through someone else's servers.
- **You cannot take it with you.** What you build lives inside the tool. You cannot turn it into a
  product of your own.
- **It is not safe enough to trust.** An agent with your passwords and full access to your systems
  is one bad instruction away from a mess.

## What OpenAgenticFramework lets you do

**Build and run agents and workflows with no lock-in.** It is free and open source. You install it
where you want: your laptop, your servers, or any cloud provider. You can move it whenever you like.

**Use any AI model, from any provider.** Mix them: a cheap model for simple steps, a strong one for
hard thinking, a private one for sensitive data. Change models without rebuilding anything.

**Run jobs wherever they need to run.** On the platform's own machines, or on your own computers
next to your data, with no limits set by a vendor on where, how long or how often.

**Turn a workflow into its own product.** Package what you built as a stand-alone app and run it on
the hosting provider you choose, with no link back to where you built it. Or sell it to your own
customers, each in a separate workspace with their data walled off.

**Stay safe and in control.** Every job runs in its own sealed space that is thrown away afterwards.
Agents never see your passwords. Important steps wait for a person to say yes, and every action is
recorded.

**Own your data.** Everything stays where you put it, and you can export your agents, workflows and
history at any time.

**Drive it any way you like.** A web page for people. An API, SDKs and an MCP server for programs and
other agents.

## Yours to own

OpenAgenticFramework is **fully open source**. It is built for you, hosted by you and run by you.

- **No limits set by a vendor.** No cap on how many agents you build or how many times they run, no
  fee per run, no time limit on a job. The only limits are the machines you choose to give it.
- **Full governance.** Who may build, who may run, what each agent may reach, which steps need a
  person's OK: you set every rule, and every action is written to an audit log you keep.
- **Transparent.** You can read every line of code and see every step an agent took, and why.
- **Customisable.** Add your own tools, plug in a different agent engine, change the screens. It is
  your copy.

## How the pieces fit together

OpenAgenticFramework is a set of pieces that work together. You use them in four steps.

```mermaid
flowchart LR
  design["1. Design<br/>Studio and control centre"]
  package["2. Package<br/>a portable bundle"]
  run["3. Run<br/>any runtime"]
  govern["4. Govern<br/>vault, approvals, audit"]
  design --> package --> run
  govern -.- design
  govern -.- run
```

**1. Design your agents and workflows.** In the **studio**, the web page
([oaf-ui](https://openagenticframework.github.io/oaf-ui/)), you describe a job in plain words and
the built-in assistant builds it, or you draw the steps yourself. Programs can do the same through
the **control centre** ([oaf-api](https://openagenticframework.github.io/oaf-api/)) and its REST
API; Python and TypeScript SDKs and MCP are planned and not released yet.

**2. Package it so it can go anywhere.** A finished agent or workflow becomes a **bundle**: one
signed file with everything it needs and no passwords inside. Install it in another workspace, give
it to a customer, or run it as a stand-alone app with no link back to where you built it.

**3. Run it on any runtime you like.** The **engine**
([oaf-orchestrator](https://openagenticframework.github.io/oaf-orchestrator/) and
[oaf-triggers](https://openagenticframework.github.io/oaf-triggers/)) starts jobs on a schedule,
from a webhook or by hand, and picks up where it left off after a crash. Each job runs in its own
**sealed box** ([oaf-runner](https://openagenticframework.github.io/oaf-runner/) and
[oaf-box](https://openagenticframework.github.io/oaf-box/)) that is thrown away afterwards. The
boxes run on whatever you have:

- **Docker** on a single machine, like a laptop or one cloud server;
- **Kubernetes**, on your own cluster or any cloud provider's;
- **your own computers**, next to your data, through the remote runner (planned, not released
  yet).

Inside the box, the agent can use any AI model from any provider, through the **agent engines**
([oaf-engines](https://openagenticframework.github.io/oaf-engines/)): a small built-in one, or
well-known coding agents.

**4. Govern everything.** Passwords live only in the **vault** and never enter a box: a
**gatekeeper** adds them on the way out, and only to sites you allowed. Each customer or team gets
its own **workspace**, walled off from the others.

**Underneath it all, the kernel.** [oaf-kernel](https://openagenticframework.github.io/oaf-kernel/)
is the shared toolkit every piece is built on. It defines exactly how the pieces talk to each other,
so each one can run on its own machine, be scaled up on its own, or be replaced, without breaking
the rest.

> Some of this works today and some is being built. See [where it stands](#where-it-stands) and the
> [roadmap](overview/roadmap.md).

## Who it is for

- **Small businesses** that want AI to handle busywork without handing their data to another company.
- **Teams in bigger companies** that must keep data in-house and show who did what.
- **Agencies and consultants** who build AI helpers for many clients and run them all, kept apart, on
  one install.
- **Developers** who want a safe place to run agents, from code or from the web page.

## Start here

| If you want to… | Read |
|---|---|
| know what it does, in plain words | [Product overview](product.md) |
| install it and build a first agent (the quickstart) | [Getting started](getting-started.md) |
| build every image yourself from the public source | [Build everything from source](operations/install.md#build-everything-from-source) |

---

## For technical readers

Everything below is for people who build or run the platform.

You build **agents** (an LLM plus tools) and wire them into **workflows** (a graph of steps). Each
run happens in its own throw-away container, called a **box**. Many companies share one install, and
each company's data is walled off from the others; each company is a **workspace**. Secrets live only
in an encrypted **vault**. A box never holds a long-lived secret: it calls out through a **broker**,
which adds the credential on the way out.

The platform is API-first. Anything the web UI can do, the API can do too, and later so can
webhooks, an MCP server and the SDKs. Other products and other agents can drive it from outside.

### The big picture

```mermaid
flowchart LR
  subgraph people[People and programs]
    builder[Builders and operators]
    outside[Outside apps and agents<br/>SDK, REST, MCP]
  end

  subgraph platform[One OpenAgenticFramework install]
    ui[Web UI<br/>oaf-ui]
    api[Control plane and public API<br/>oaf-api]
    engine[Run engine<br/>oaf-orchestrator + oaf-runner]
    box[(Boxes, one per run<br/>oaf-box + oaf-engines)]
    broker[Broker and egress proxy<br/>oaf-runner]
    vault[(Vault<br/>inside oaf-api)]
    trig[Triggers<br/>oaf-triggers]
  end

  subgraph world[Outside services]
    llm[LLM providers]
    tools[Tool services and MCP servers]
  end

  builder --> ui --> api
  outside --> api
  trig --> engine
  api --> engine --> box
  box -- "the only way out" --> broker
  broker --> llm & tools
  api --> vault
```

Every piece lives in its own repository. [Components](components.md) lists them all, with what
each one does and how far along it is. [How it works](how-it-works.md) walks through what runs
today and how a request moves through it.

### Where it stands

The newest platform release is listed on the
[Releases page](https://github.com/OpenAgenticFramework/OpenAgenticFramework/releases), with what
changed and its known issues; `release.yaml` at that tag pins every image by digest. Every release
passes the release gate before it is published: `docker compose up` on the exact pins, the signed
platform packages, the restore drill, the upgrade from the previous release, the workflow tests and
box isolation.

What a release does today: one-machine install with browser setup, accounts and workspaces, the
vault, AI providers, the assistant, agents and their tools, workflows with approvals, triggers
(webhooks, schedules, watchers), and every run in a sealed box. Phases 1 to 4 of the
[roadmap](overview/roadmap.md) (foundation, run engine, agents, workflows) are done. Phase 5, the
outside doors (MCP, the SDKs, templates, remote runners), and phase 6, the software factory, are
still to come; [Support](https://github.com/OpenAgenticFramework/OpenAgenticFramework/blob/main/SUPPORT.md)
lists what does not work yet.

### Technical guides

| If you want to… | Read |
|---|---|
| understand what runs and how the pieces talk | [How it works](how-it-works.md) |
| find the repository behind a piece | [Components](components.md) |
| see the full design overview, with every diagram | [How it fits together](overview/README.md) |
| read the architecture: processes, storage, decisions | [Architecture](architecture/README.md) |
| read the exact interface of one module | [Module contracts](architecture/contracts/README.md) |
| build and test it yourself | [Developer guide](development.md) |

### Licence

Everything is licensed under the **Apache License 2.0** — the platform, the SDKs and the sample
app alike. One licence across the whole project, so what you build on it, run on it or sell with it
carries no copyleft obligation back to us.
