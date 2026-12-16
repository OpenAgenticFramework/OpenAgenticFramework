---
title: Operator guide
nav_order: 8
---

# Operator guide

This guide is for the person who installs and runs an OpenAgenticFramework server. It follows the
one-machine Docker Compose install from an empty host to a signed-in operator with a working AI
provider and a runner that passed its isolation check. Read these pages at the release tag you install: each describes that
release, and was checked against a fresh install of it.

Read the pages in order the first time:

1. [Install](install.md): what the host needs, the settings to choose, `docker compose up`, and the
   one password you must keep from the first start.
2. [First sign-in](first-run.md): the setup link, the first admin account and its two-factor
   verification, the master key backup, and what to do if the link is lost.
3. [Add an AI provider key](provider-key.md): signing in to the API from a terminal, the egress
   allowlist entry most hosted providers need, and adding the key.
4. [Check the runner](runner-check.md): how to tell that the part which runs agents is up and can
   start sealed boxes.
5. Your first agent: on Home, ask the assistant for it in plain words, or build one under
   **Agents** ([the assistant](../user/en/assistant.md), [agents](../user/en/agents.md)).
6. [What the install runs](services.md): every service and one-shot step, the container engine
   socket, the volumes and what a backup must hold, and what this release does not run.

Then, to look after the install:

- [Send email](email.md): connecting an SMTP server so the install can send sign-up, reset,
  invitation, alert and approval emails, testing it, and what happens when the server is down.
- [See every workspace and user](workspaces-and-users.md): the operator's read-only lists of every
  workspace and account on the server, with search.
- [Backup and restore](backup-restore.md): where the maintenance commands run, the maintenance
  session on a Compose install, taking a backup, restoring it, and the restore drill.
- [Upgrade and rollback](upgrade-rollback.md): checking an upgrade on a copy of the data, upgrading,
- [Coding tools](coding-tools.md): adding Qwen Code or Claude Code as an engine with `./oaf coding-tool`.
  and rolling back.
- [Remove the install](install.md#remove-the-install), [troubleshooting](install.md#troubleshooting)
  and [where to report a problem](install.md#report-a-problem) are on the install page.

Once the install runs, [example dashboards](dashboards/README.md) show the run queue, runners and
boxes, and platform health in Grafana, with suggested alert levels.

## The one thing to know before you start

The server protects every stored secret (provider keys, connection tokens, stored files) with a
single **master key**. Setup makes you download an encrypted backup of it and prove that the backup
opens. **If you lose the master key and that backup, every stored secret is gone for good.** Nothing
on the server or anywhere else can bring it back. Keep the backup file and its passphrase somewhere
that survives the server.

## Related pages

- [Reach it at a real address over HTTPS](public-address.md): the bundled proxy, the certificate, the
  origins that must be set before setup, and `OAF_TRUSTED_PROXIES`.
- [Production readiness](production-readiness.md): what test installs do differently, and what
  production must do instead.
- [Getting started](../getting-started.md): the short version of install and first-run setup.
- [Letting an agent open pull requests on a GitHub repository](repo-slice.md): the next step once a
  provider works.
- The [developer guide](../development.md#run-everything-docker-compose-up) lists every Compose
  setting.
