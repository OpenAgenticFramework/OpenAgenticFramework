---
title: Getting started
nav_order: 3
---

# Getting started

This is the quickstart: from an empty machine to a first agent that answers. Each step links to the
page with the details.

## What you need

- A 64-bit x86 (amd64) Linux machine with at least 4 GB of memory and 20 GB of free disk.
- Docker Engine 26 or later with Compose 2.26 or later (`docker compose`, not `docker-compose`).
- `git` and `curl`.
- Ports 8080 (web UI) and 8000 (API) free.
- A key for an AI provider, or an Ollama server you run yourself.

No account, SSH key or registry login is needed. [What the host needs](operations/install.md#what-the-host-needs)
has the full list.

## 1. Get the files

```bash
git clone https://github.com/OpenAgenticFramework/OpenAgenticFramework.git
cd OpenAgenticFramework
TAG=$(git tag --list 'v20*' --sort=-version:refname | head -n 1)
[ -z "$TAG" ] || git checkout "$TAG"   # the newest release, if one is tagged; otherwise main
```

## 2. If you browse from another machine, set the addresses first

The defaults assume you open the UI on the server itself, at `localhost`. If you will use a browser
on another machine, create a `.env` file next to `compose.yaml` **before the first start**, with
the server's address (here `192.0.2.10`) and your ports:

```bash
OAF_UI_ORIGIN=http://192.0.2.10:8080
OAF_ALLOWED_ORIGINS=["http://192.0.2.10:8080"]
OAF_API_BASE_URL=http://192.0.2.10:8000
OAF_API_PUBLIC_ORIGIN=http://192.0.2.10:8000
```

Other settings, such as different ports, are under [Settings](operations/install.md#settings).

**If the server will be on the public internet at a real name over HTTPS**, do not use the lines
above. Set the `https://` origins and `OAF_PUBLIC_DOMAIN` as
[Reach it at a real address over HTTPS](operations/public-address.md) shows, and start step 3 with
`docker compose --profile tls up -d`. The origins are recorded when the first administrator is
created and cannot be corrected from the environment afterwards.

## 3. Start it

```bash
docker compose up -d
```

The first start downloads the images, so how long it takes depends on your network.

The platform images are public in `ghcr.io/openagenticframework`; `docker compose up -d` pulls
them with no login. To build every image yourself from source instead, then continue at step 4
from the folder that build uses, see
[Build everything from source](operations/install.md#build-everything-from-source).

Check that it is up:

```bash
docker compose ps
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8000/readyz   # 200
```

If you set `OAF_API_PORT` in step 2, use that port instead of `8000`. Another program on the
usual port answers with something else, such as `404`.

## 4. Keep the maintenance password

The first start prints the password of the `oaf_maint` database login once, and stores it nowhere.
Copy it into your own password manager now:

```bash
docker compose logs --no-log-prefix bootstrap
```

You need it later, for example to get a new setup link.

## 5. Sign in for the first time

Get the one-time setup link:

```bash
docker compose logs --no-log-prefix first-boot
```

Open it in a browser. Setup takes you through its steps in order: your account and two-factor
verification, a backup of the master key, your AI provider, sign-in options and an isolation check.
[First sign-in](operations/first-run.md) describes each one.

- **A provider on your own network, such as Ollama, needs an egress allowlist entry** before
  setup's provider test can reach it. Hosted providers (OpenAI, Anthropic, OpenRouter, Gemini) do
  not. [Add an AI provider key](operations/provider-key.md) has the details.
- **The isolation check** (step 6) can fail on a host firewall. [Check the runner](operations/runner-check.md)
  shows what to allow.
- **The link expired, or names the wrong address?** Fix the addresses (step 2 above), then print a
  new link. It asks for the maintenance password:

  ```bash
  docker compose run --rm --no-deps first-boot oaf-admin setup-link
  ```

## 6. Create your first agent

After setup you land on **Home**, signed in.

- **With the assistant:** on Home, give the assistant an AI provider and model. It then asks up to
  five short questions about your work; answer them, or choose **Skip for now** to go to Agents.
  Choose **Build an agent** (or **Build with the assistant** on the Agents page) and say in plain
  words what the agent should do. For the assistant, pick a
  model marked **Recommended for building**; the agents it builds can use any model, including
  cheaper ones.
  [The assistant](user/en/assistant.md) shows how.
- **By hand:** open **Agents**, choose **New agent**, give it instructions and a model, and
  **Publish** it. Then start a **New chat** with it. [Agents](user/en/agents.md) covers every tab.

## Next

- [Install](operations/install.md): settings, troubleshooting, stopping and removing the install.
- [Operator guide](operations/README.md): backups, upgrades and maintenance.
- [How it works](how-it-works.md): the services and how they talk to each other.
- [Developer guide](development.md): working on the code.
- **Found a problem?** [Open an issue](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/new?template=bug_report.md).
