---
title: Getting started
nav_order: 3
---

# Getting started

You need a 64-bit x86 Linux machine with at least 4 GB of memory, 20 GB of free disk and Docker
Engine 26 or later. No account or credential is needed: the repository and the images are public.

Follow the [install guide](operations/install.md) to check host requirements, select a release
(the newest is listed on the
[Releases page](https://github.com/OpenAgenticFramework/OpenAgenticFramework/releases)), and start
the platform with Docker Compose. The guide covers network settings, the one-time setup link, the
runner check, troubleshooting, removing the install and where to report a problem.

After setup, open the web UI at <http://localhost:8080> if you kept the default port and are on the
Docker host. For a different host or port, use the address you configured during installation.

- [Operator guide](operations/README.md) covers deployment and maintenance.
- [How it works](how-it-works.md) describes the services and how they communicate.
- [Developer guide](development.md) covers working on the platform locally.
