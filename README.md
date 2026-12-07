# OpenAgenticFramework

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://www.apache.org/licenses/LICENSE-2.0)

> **Build, ship, and own your AI agents and workflows across local, remote, or hybrid setups, with any model and zero vendor lock-in.**

OpenAgenticFramework is a fully Open Source platform for designing, testing and running agentic
solutions: agents and the workflows around them. It gives you the same infrastructure the industry
leaders sell, and it lets you use, serve and sell what you build on it. Build on OAF cloud services
and deploy to your own remote runners. Run it in the cloud, fully on premises, or both.

**Documentation:** <https://openagenticframework.github.io/OpenAgenticFramework/>. New to it? Read the
[product overview](https://openagenticframework.github.io/OpenAgenticFramework/product.html). This
repository is the hub. Every component's site links back here.

The platform release includes browser setup, the assistant, agents and workflow execution. The
[release manifest](release.yaml) records the component images used by the current checkout.

## About

You build **agents** (an LLM plus tools) and wire them into **workflows**. Every run happens in its
own isolated container. Many companies share one install, each in its own walled-off workspace.
Secrets live only in an encrypted vault.

It is API-first. Anything the UI can do, the API can do too, and later so can webhooks, an MCP
server and the SDKs.

## How it fits together

```mermaid
flowchart LR
  ui[oaf-ui] --> api[oaf-api]
  api --> runner[oaf-runner]
  api --> pg[(PostgreSQL)]
  kernel[oaf-kernel] -. contracts .-> api & runner
  glue[this repository] -. "release.yaml pins" .-> api & ui & runner
```

| This repository holds | Where |
|---|---|
| The install: `release.yaml` pins, generated `compose.yaml` | repository root |
| The design overview and the architecture | [`docs/overview/`](docs/overview/README.md), [`docs/architecture/`](docs/architecture/README.md) |
| The module contracts, M01 to M18 | [`docs/architecture/contracts/`](docs/architecture/contracts/README.md) |
| The release gate, smoke and first-run end-to-end tests | `scripts/`, `e2e/`, `.github/workflows/` |
| The developer guide | [`docs/development.md`](docs/development.md) |

Every component has its own repository and site. The
[components page](https://openagenticframework.github.io/OpenAgenticFramework/components.html)
lists them all.

## Start here: install it

You need a 64-bit x86 Linux machine with at least 4 GB of memory, 20 GB of free disk, and Docker
Engine 26 or later with Compose 2.26 or later. No account, SSH key or registry login is needed.

```bash
git clone https://github.com/OpenAgenticFramework/OpenAgenticFramework.git
cd OpenAgenticFramework
TAG=$(git tag --list 'v20*' --sort=-version:refname | head -n 1)
[ -z "$TAG" ] || git checkout "$TAG"   # the newest release, if one is tagged; otherwise main
docker compose up -d
docker compose logs --no-log-prefix bootstrap    # the maintenance password, shown once: keep it
docker compose logs --no-log-prefix first-boot   # your one-time setup link
```

**The platform images in `ghcr.io/openagenticframework` are not public yet.** Until they are,
`docker compose up -d` stops with `denied` on the first image pull. Build the images yourself
instead: [Build everything from source](docs/operations/install.md#build-everything-from-source).

That is the short version. [Getting started](docs/getting-started.md) is the quickstart, from an
empty machine to a first agent. The [install guide](docs/operations/install.md) has the details: it
checks the host, keeps the one password the first start prints, and covers settings,
troubleshooting and removing the install. Releases and their known issues are on the
[Releases page](https://github.com/OpenAgenticFramework/OpenAgenticFramework/releases).

**Found a problem?** [Open an issue here](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/new?template=bug_report.md),
even if you are not sure which component is at fault.

## Contributing

We welcome contributions. Please read our [Contributing Guidelines](CONTRIBUTING.md) before
submitting a pull request. First-time contributors sign a Contributor License Agreement.

## Security

If you discover a security vulnerability, please follow our [Security Policy](SECURITY.md).

## License

This is licensed under the [Apache License 2.0](LICENSE).

SDKs and app templates are licensed under the Apache License 2.0. Those directories carry their own
`LICENSE` file.

Copyright (c) 2026 AInvirion LLC.
