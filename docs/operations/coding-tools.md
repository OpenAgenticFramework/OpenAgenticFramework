# Coding tools

An install can run agents on ACP coding tools besides the built-in engines. The release knows
three: `qwen-code` (Qwen Code, OpenAI chat protocol), `pi` (Pi, OpenAI chat protocol) and
`claude-code` (Claude Code, Anthropic messages protocol). Run every command from the folder that holds `compose.yaml`. You need Docker; nothing
else is installed on the host.

```bash
./oaf coding-tool add qwen-code        # or a settings file: ./oaf coding-tool add ./my-tool.yaml
./oaf coding-tool list
./oaf coding-tool remove qwen-code     # or one version: qwen-code@0.30.0
./oaf coding-tool upgrade --to <tag>   # before an upgrade, see below
```

`add` builds the tool's image on this release's engine image, on this machine. Nothing is
downloaded from us for it, and the image is never published. It pushes the image to a registry
container, `oaf-coding-tools-registry`, that listens on 127.0.0.1 only (port 5055, or
`OAF_CODING_TOOLS_REGISTRY_PORT`). Then it runs the image's own check, and only if every check
passes does it write `coding-tools.json` and `compose.local.yaml`, set
`COMPOSE_FILE=compose.local.yaml` in `.env`, and run `docker compose up -d`. If the build or a
check fails, no file changes and nothing restarts. If `up` fails, the old files are put back.

The check runs the real tool against a scripted model, with no key, on a private Docker network:

- `edits_a_file`: the tool wrote the file it was asked to write.
- `calls_the_toolset`: the tool called the platform's `save_artifact`, so a run can save its work.
- `stops_at_the_step_limit`: a model that never stops is ended at the agent's step limit.
- `reaches_only_the_gate`: the tool opened no connection to anything but the step gate.

In a run the tool gets only the run's own short-lived token for the step gate. It never sees a
provider key. Pick the provider when you make the agent; the picker offers only providers that
speak the tool's protocol. OpenRouter speaks only the OpenAI format, so Claude Code needs an
Anthropic key.

Removing a tool keeps its image in the registry, so adding it back is quick. A version already
published keeps running on the release it was published with, the tool included. Publishing an
agent still set to a removed tool fails with `engine.not_found` until you move it to another engine.

Limits: tool images live in the registry on 127.0.0.1, so a runner on another machine cannot pull
them. Added tools work with release installs, not from-source ones.

## Upgrading with tools added

A tool is built on one release's engine image, and the compose generator refuses a tool built on
another. So before an upgrade, run `./oaf coding-tool upgrade --to <tag>`. It rebuilds and checks
every added tool on the new release and writes `compose.<version>.yaml` and
`coding-tools.<version>.json`. It changes nothing that is running. Then follow
[Upgrade and rollback](upgrade-rollback.md) with that compose file, and when the upgrade is done,
check out the tag, move `coding-tools.<version>.json` to `coding-tools.json` and
`compose.<version>.yaml` to `compose.local.yaml`. `.env` keeps `COMPOSE_FILE=compose.local.yaml`.
`./oaf` manages only that value of `COMPOSE_FILE`: if `.env` names another file, `add` and
`remove` refuse rather than replace it.
