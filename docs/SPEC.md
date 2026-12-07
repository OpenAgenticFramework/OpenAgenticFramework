# OpenAgenticFramework (glue) — specification of this repository's own deliverables

The rest of this repository *is* the platform's specification (design, architecture, contracts,
plans). This file specifies only what the glue repository itself **builds**: the release manifest, the
generated install (compose, later Helm), the CI checks and the release gate, the integration, chaos,
topology and exit suites, the probes, the documentation it owns, and the factory templates. Where this
file and the design, an ADR or a contract disagree, they win.

## 1. Purpose and scope

**Why it exists.** Design 8.5 splits the platform into thirteen repositories, each releasing on its
own. Something must say which versions make one platform release, prove that exact set works together
before it is called a release, and give `docker compose up` one file to run. That is this repository
(ADR 0021). It is also the hub where design work happens before any code: a contract change is a design
change reviewed here first, then implemented in `oaf-kernel` (design 8 point 2).

**What it owns:**

| Area | What | Source |
|---|---|---|
| Hub documents | design, ADRs, `rules.md`, `rulings.md`, contracts M01–M18 and their index, phase plans, overview, roadmap, decisions, gaps, coverage, development guide, go-public checklist | design 8.5; roadmap |
| Epics and maintainer decisions | one `epic` issue per phase listing every task issue; `needs:human` issues D1–D14 and owner actions (glue#39, #41, #42, #43) | roadmap; decisions.md |
| Contract amendments per phase | Task 0 of phases 2–6 (P2-0h, P3-0, P4-0, P5-0, P6-0); architecture fixes P1-40 | decisions.md part b |
| Contract consistency checks | `scripts/contracts/` in CI | ruling L62 / T8; P1-27 |
| Release manifest | `release.yaml`: every piece by version and digest, its kernel version | ADR 0021 points 1–2 |
| Generated install | `compose.yaml` (P1-27 on), `compose.app-runtime.yaml` (P5-7d), Helm values (P6-4a), drift-checked | ADR 0021 point 3; ADR 0012; M17 *Repository* |
| Release process | propose-release workflow (P1-45), release gate (P1-27), platform version numbers | ADR 0021 points 4–5 |
| Cross-repository checks | `dependents.yaml` equals the release's kernel dependents; shared licence workflow | ADR 0021 point 6; P1-37 |
| Suites | smoke, first-run job, chaos (phases 2 and 4), separate-hosts topology gate, integration tests, SDK scenario, app-runtime clean-host run, Kubernetes gates, one exit run per phase | design 9; phase plans |
| Probes | managed Postgres (done), one-day DOKS cluster (cost-gated) | ADR 0012 |
| Documentation it writes | operator guide `docs/operations/`, user help `docs/user/`, builder docs `docs/builders/`, `docs/sdk.md`, `docs/app-runtime.md`, `docs/runners.md`, `docs/install/`, `docs/factory/`, walkthrough in `docs/overview/README.md`, human-check write-ups, release checklist | P1-41/42/43, P2-11, P3-11/16, P4-13, P5-3c/7d, P6 |
| Factory content (phase 6) | GitHub App manifest and repository ruleset; templates `ainvirion/coding-agents@1.0.0` and `ainvirion/factory@1.0.0`; side-by-side record | phase 6 Tasks 1, 2, 3, 5 |
| Hosted install (phase 6) | Helm chart `deploy/helm/oaf/`, `deploy/do/` scripts, first DigitalOcean install | ADR 0012; P6-4a/4c |

**What it must not do (owned elsewhere):**

- Implement a module, define a Python type for a contract, or ship an image: contract code is
  `oaf-kernel`'s; each service lives in its own `oaf-…` repository.
- Change another repository. A finding against another repository becomes an issue there.
- Tag a release or a piece, or publish anywhere: a maintainer tags; nothing goes to PyPI or npm before go-public.
- Merge anything on behalf of the factory, or write to a public repository (phase 6 Gaps G24, G25).
- Decide a maintainer question (`needs:human`).

## 2. Diagrams

### 2.1 Where it sits

```mermaid
flowchart TB
  subgraph glue["OpenAgenticFramework (glue)"]
    docs["design, ADRs, contracts,<br/>plans, epics, decisions"]
    rel["release.yaml<br/>(versions + digests)"]
    gen["gen_compose.py, gen_helm_values.py"]
    out["compose.yaml, compose.app-runtime.yaml,<br/>Helm values.generated.yaml"]
    suites["release gate, smoke, first-run,<br/>chaos, topology, integration, exit runs"]
    fac["factory/ (Apache-2.0)"]
    rel --> gen --> out --> suites
  end
  docs -- "contract text" --> kernel["oaf-kernel<br/>types, fakes, suites, dependents.yaml"]
  kernel -. "dependents.yaml (deploy key)" .-> suites
  services["oaf-api, oaf-orchestrator, oaf-triggers,<br/>oaf-runner, oaf-box, oaf-engines, oaf-ui"] -- "images by digest (GHCR)" --> rel
  api["oaf-api release assets"] -- "openapi/v1.json, versions file" --> rel
  rr["oaf-remote-runner"] -- "version, commit sha" --> rel
  sdks["oaf-sdk-python, oaf-sdk-typescript"] -- "live suites" --> suites
  sample["oaf-sample-app"] -- "e2e test" --> suites
  fac -- "published through the Python SDK" --> platform["a running install"]
  docs -- "epics, issues" --> issues["task issues in every repository"]
```

### 2.2 How a platform release is made (ADR 0021 points 4–5)

```mermaid
sequenceDiagram
  participant Piece as service repo (merge to main)
  participant GHCR as private GHCR
  participant PR as propose-release workflow (glue)
  participant Gate as release gate (glue CI)
  participant M as Maintainer
  Piece->>GHCR: image pushed, by digest
  M->>PR: workflow_dispatch (main only, `release-proposal` environment)
  PR->>PR: bump release.yaml to latest (or named) versions, by digest
  PR->>PR: regenerate compose.yaml (and Helm values)
  PR->>Gate: pull request opened
  Gate->>Gate: kernel-major, compose-drift, dependents, contracts
  Gate->>Gate: compose up from exact digests on a clean runner
  Gate->>Gate: integration suite, restore drill, upgrade from previous release (pre-upgrade dry run), previous release's contract tests vs new schema
  alt all green
    Gate-->>M: mergeable
    M->>M: merge, tag YYYY.M.N = the platform release
  else any red or missing
    Gate-->>PR: blocked (could not run = fail)
  end
```

### 2.3 How a contract change lands (development guide; ADR 0021 points 6–8)

```mermaid
sequenceDiagram
  participant Glue as glue repo (Task 0 PR)
  participant K as oaf-kernel
  participant D as each dependent (kernel-contract.yml)
  participant Coord as coordinator / maintainer
  Glue->>Glue: amend docs/architecture/contracts, run check_contracts + plant_faults
  Glue->>Coord: review as a design change, then merge
  K->>K: types, fake, contract suite (PR)
  Note over K,D: until the two Apps exist (owner issue 43), each dependent runs nightly against kernel main and records the resolved sha
  K->>D: (with the dispatch App) run contract tests on this kernel commit, fail closed on a missing result
  K->>Coord: tag gate: every dependent green on the exact commit
  Coord->>K: tag (minor if additive, major if breaking)
  K->>D: pin-bump pull request (pin-bump App), merged by a person
```

### 2.4 The compose install as it grows

```mermaid
flowchart LR
  subgraph net_public["published ports"]
    ui["ui"]
    api["api (gateway)"]
  end
  subgraph net_internal["internal network only"]
    auth["auth (oaf-auth) :8001"]
    worker["worker (oaf-worker)"]
    runner["runner :8002<br/>(Docker socket: only here)"]
    orch["orchestrator :8003<br/>+ orchestrator-worker"]
    trig["triggers :8004<br/>(+ triggers-smtp, profile inbound-email)"]
    broker["broker + API relay<br/>(joined to each run network)"]
    files["files-maintenance"]
    pg[("postgres 16<br/>pgvector from phase 3")]
  end
  mig["migrate-api, migrate-runner,<br/>migrate-orchestrator, migrate-triggers<br/>(owner login only)"] --> pg
  fb["first-boot<br/>(setup link in the log)"] --> pg
  ui --> api
  api --> auth & runner & orch
  api & auth & worker & runner & orch & trig & files --> pg
  orch --> runner
  runner --> broker
  mk[("master-key volume<br/>separate from db volume and backups")] --- api
```

Phase 1 (P1-27): `postgres`, `migrate-api`, `migrate-runner`, `first-boot`, `api`, `auth`, `worker`,
`runner`, `ui` (and a `sweeper` only if decision D1 picks its own login). Phase 2 (P2-11) adds
`orchestrator`, `orchestrator-worker`, `triggers`, `broker`, `files-maintenance` and the diagnostic
image. Phase 3 (P3-12) switches Postgres to `pgvector/pgvector:0.8.0-pg16` and pins engine and box
images. Phase 4 (P4-10) adds `triggers-smtp` under the `inbound-email` profile (off by default).

### 2.5 States this repository owns

A release proposal:

```mermaid
stateDiagram-v2
  [*] --> proposed: propose-release opens PR
  proposed --> gating: release gate starts
  gating --> red: any check fails or could not run
  red --> proposed: new pins pushed
  gating --> green: every check passed on the exact digests
  green --> released: merged and tagged by a maintainer
  released --> [*]
```

An exit-run line (every `tests/exit/phase<N>.sh` check):

```mermaid
stateDiagram-v2
  [*] --> running
  running --> PASS
  running --> FAIL: assertion failed (with why)
  running --> NOT_RUN: precondition missing
  NOT_RUN --> phase_blocked
  FAIL --> phase_blocked
  PASS --> [*]
  phase_blocked --> [*]: phase does not close
```

### 2.6 The factory workflow (phase 6 Task 3)

```mermaid
sequenceDiagram
  participant GH as GitHub (private oaf-... repo)
  participant T as oaf-triggers (signature profile github)
  participant WF as factory workflow (oaf-orchestrator)
  participant I as implementer (engine A, remote runner "factory")
  participant R as reviewer (engine A)
  GH->>T: issues.labeled (X-Hub-Signature-256)
  T->>WF: start run (once per delivery)
  WF->>WF: condition: label == trigger_label and repo listed
  WF->>GH: label factory:working, comment "picked up"
  WF->>I: child run (git binding, minted one-repo token via broker)
  I-->>WF: verification counts, pushed branch oaf/...
  alt not succeeded or not green or not pushed
    WF->>GH: comment counts, label factory:failed (no PR)
  else
    WF->>WF: scrub texts against forbidden_patterns
    WF->>GH: open PR (never merge)
    WF->>R: child run on the PR head
    alt review output missing or invalid
      WF->>GH: "review did not run", label factory:review-missing
    else
      WF->>GH: review (COMMENT), labels factory:reviewed, results comment
    end
  end
```

## 3. Interfaces

### 3.1 Produces

**`release.yaml`** (ADR 0021 point 1; today only `api` and `ui` by tag). Per piece: package name and
exact version, image reference **by digest**, the `oaf-kernel` version it was built against. Also: the
remote-runner version, the UI build, the minimum remote-runner version, the bundle manifest version this
release writes. Growth by task:

| Task | Adds |
|---|---|
| [P1-27](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/35) | `auth`, `runner`, `migrate` pieces and each piece's kernel version; digests (amendment A3) |
| [P2-11](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/71) | `orchestrator`, `orchestrator-worker`, `triggers`, `runner-sweeper`, `files-maintenance`, `box-diagnostic` image, migrate steps |
| [P3-12](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/77) | `engines` (`minimal`, `engine_a` digests), `box`, `platform_root_fingerprint` |
| [P4-10](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/82) | the workflow image digest; every phase 4 repository tag |
| [P5-12](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/90) | the published `openapi/v1.json` pinned with `oaf-api`; SDK and sample-app commits go in the results table, **not** here |
| [P6-1r](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/93) | `remote_runner: {version, sha, minimum}` |

**Generated files:** `scripts/gen_compose.py release.yaml > compose.yaml` (P1-27; `--host <name>` emits
one host's slice, P2-12; profile `app-runtime` writes `compose.app-runtime.yaml`, P5-7d);
`scripts/gen_helm_values.py` writes `deploy/helm/oaf/values.generated.yaml` (P6-4a).

**CI jobs and workflows:**

| Job / workflow | What it checks | Task |
|---|---|---|
| `Validate Repository Files`, markdown lint | required files; markdown | phase 0 (exists) |
| `Smoke (docker compose)` → `scripts/smoke.sh` | compose defaults, images equal `release.yaml`, `/healthz`, `/readyz`, `config.json`; later the setup-link log line and `GET /v1/setup` → `{"open": true}` (P1-27), a diagnostic run to `succeeded` with p95 event latency (P2-11), an agent run on a scripted provider (P3-12) | phase 0, P1-27, P2-11, P3-12 |
| `contracts` | `check_contracts.py` 0 problems; `plant_faults.py` all caught (19, plus each new check's plant) | P1-27, P1-43 |
| `compose-drift` | regenerate, fail on any difference | P1-27 |
| `kernel-major` | refuse pieces built on different kernel majors; warn on minors | P1-27 |
| `release-gate.yml` | compose up on exact pins, `oaf-admin restore-drill`, upgrade from the previous release with `upgrade-check`; later phase 4 integration tests, the remote-runner test, the expand-only lint and a kind install of the chart | P1-27, P4-10, P6-1r, P6-4a |
| `dependents` | `check_dependents.py release.yaml <kernel checkout>` | P1-37 |
| `licences-reusable.yml` (`on: workflow_call`) | dependencies against `scripts/licences/allowlist.txt`; called by `oaf-api` (P1-35), `oaf-runner` (P1-36) and later repositories | P1-37 |
| `first-run` (self-hosted) | fresh clone, `docker compose up`, `test_clean_install_reaches_home_through_setup_with_no_hand_edits`; required check | P1-46 |
| `propose-release.yml` (`workflow_dispatch`, main only, in the `release-proposal` environment restricted to main) | opens the `release.yaml` bump PR, digests only | P1-45 |
| `chaos.yml` (nightly and before a release) | the chaos suites | P2-3c, P4-11 |
| `sdk-scenario.yml` | both SDKs run `tests/sdk-scenario/scenario.md` against a live install | P5-3c |
| `app-runtime.yml` | signed bundle runs on a second host with the builder blocked | P5-7d |
| `mcp-agent.yml` | a scripted MCP client drives the platform | P5-12 |
| Helm drift, `helm lint`, chart tests | values match `release.yaml`; rendered manifests obey ADR 0020 and the restricted boxes | P6-4a |

**Suites and their exact checks:** see each task issue in this repository. Exit runs:
`tests/exit/phase1.sh` … `phase5.sh` (P1-33, P2-14, P3-15, P4-14, P5-12) and
the phase 6 exit record (P6-8), which is not published.

**Factory (phase 6):** `factory/github-app-manifest.json` (permissions exactly `contents: write`,
`pull_requests: write`, `issues: write`, `metadata: read`; event `issues`);
`factory/repo-ruleset.json` (`non_fast_forward` and `deletion` on `refs/heads/oaf/**` and the default
branch, no bypass actor); `factory/scripts/check_repo_rules.py --repo <owner/name>`;
`factory/scripts/publish_templates.py` (idempotent: a re-publish answers `template.version_exists` and
exits 0); templates `ainvirion/coding-agents@1.0.0` (agents `implementer`, `reviewer` on engine A) and
`ainvirion/factory@1.0.0` (one workflow, section 2.6); `factory/scripts/side_by_side.py` (read only).

**Helm chart (P6-4a):** one Deployment and Service per process (`api`, `auth`, `orchestrator`,
`triggers`, `runner-controller` with 1 replica and `Recreate`, `broker` with N replicas, `ui`); the
migrate step as a pre-install/pre-upgrade **hook Job** holding the owner login alone; per-service Secrets
mounted only into their service; NetworkPolicies admitting only listed callers on `:9000`; namespace
`oaf-boxes` (restricted, default deny); namespace `oaf-maint` that no `oaf-…` ServiceAccount can read;
only `runner-controller` may create pods, Secrets and NetworkPolicies, and only in `oaf-boxes`; Ingress
for `api` (SSE buffering off, read timeout ≥ 120 s) and `ui`; the runner gateway's TLS pass-through
Service; master key on a dedicated PersistentVolume mounted only into `api`.

### 3.2 Consumes

| What | From | Used by |
|---|---|---|
| Images by digest | every service repository's image workflow, private GHCR | `release.yaml`, every suite |
| `openapi/v1.json` and the versions file | `oaf-api` release assets (ADR 0011 point 1) | `release.yaml` (P5-12); the isolation suites generate calls from it |
| `dependents.yaml` | `oaf-kernel` ([P1-34](https://github.com/OpenAgenticFramework/oaf-kernel/issues/17)), read with `OAF_KERNEL_DEPLOY_KEY` | `check_dependents.py` |
| `oaf-migrate` | `oaf-kernel` (in each service image) | compose migrate services, Helm hook Job |
| `oaf-admin first-boot`, `setup-link`, `backup`, `restore`, `restore-drill`, `upgrade-check --to`, `upgrade --to`, `rollback` | [M17 §2b](https://github.com/OpenAgenticFramework/OpenAgenticFramework/blob/main/docs/architecture/contracts/M17-install-setup.md), built in `oaf-api` ([P1-26](https://github.com/OpenAgenticFramework/oaf-api/issues/19)) | compose `first-boot`, release gate, exit runs, Helm, DigitalOcean |
| Public operations driven by suites | M17 `GET /v1/setup`; M12 `getHealth`; M02 `createBuyerTenant`; M04 `createProvider`; M09 `startRun`, `getRun`, `listRuns`, `listRunEvents`, `listRunSteps`; M06 `createAgentTest`, `runAgentTests`; M14 `createTemplate`, `publishTemplateVersion`, `exportDefinitionsToGit`; M10 `listInstallationRunners`; M13 audit export | smoke and exit runs, factory scripts (through the Python SDK) |
| The remote-runner program | `oaf-remote-runner` ([P6-1n](https://github.com/OpenAgenticFramework/oaf-remote-runner/issues/1)), pinned by 40-hex commit sha | `docs/runners.md`, P6-1r |
| SDK live suites | `oaf-sdk-python`, `oaf-sdk-typescript` | P5-3c |
| Sample-app e2e | `oaf-sample-app` | P5-12 check 1 |
| `FakeGitHub` | `oaf-kernel` `testing/fake_github.py` (P6-0b) | factory tests |

## 4. Data and security

This repository owns **no database and no runtime data**. It owns files: `release.yaml`, the generated
install files, the contract text, results under `probes/results/`, `tests/chaos/results/`, the plans'
results tables and the human-check write-ups. The security rules it carries into what it generates:

- **No `.env`, no hand edits.** Every compose variable has a working default; the operator overrides from
  the shell.
- **Service tokens:** one compose secret (or Kubernetes Secret) per service, mounted only into that
  service (ADR 0020 point 3).
- **Database logins:** the owner login only in the migrate step; `oaf_maint` never readable by a service
  (on Kubernetes, a separate namespace); operator commands take it at run time (ADR 0010 point 7a).
- **Master key:** its own volume, outside the database volume and the backup set (ADR 0016 point 10);
  on DigitalOcean a dedicated PersistentVolume mounted only into `api`, its sealed backup confirmed by
  the operator (phase 6 G10).
- **Networks:** only `api` and `ui` publish ports; internal listeners on the internal network only (ADR
  0020 points 1, 5); one internal Docker network per run with no host address, boxes unprivileged,
  `NET_RAW` dropped (ADR 0019 point 3); on Kubernetes, box egress only to the broker, no DNS egress, the
  box → broker hop and cross-node calls encrypted by the CNI (phase 6 G8, G9).
- **Credentials in CI:** a job-private Docker config per job; the deploy key for kernel reads only; no
  personal access tokens; no `workflow_dispatch` publish without an environment with required reviewers
  (ADR 0021 point 9).
- **Cloud spend and resources:** created only after the spend is approved; destroyed by `trap` on every exit path;
  each probe has a negative control.
- **Factory:** minted one-repository tokens only (never a key in a box); no force-push, no ref deletion,
  no merge; private `oaf-…` targets only; the App's private key goes into the vault through the UI, never
  into a file or message (phase 6 Task 1).
- **Tenant data in records:** pasted outputs (e.g. `listInstallationRunners`) contain no tenant data.

## 5. Numbers

| What | Value | Source |
|---|---|---|
| Smoke deadlines today | 180 s deadline, 90 polls, `up` timeout 240 s, 3 attempts, teardown 120 s | `scripts/smoke.sh` |
| Diagnostic run in smoke | `succeeded` within 60 s; event p95 ≤ 1 s printed | P2-11 |
| Chaos, phase 2 | 4 scenarios × 10 repetitions = 40; never `running` after 5 min; effect count ≤ 1 per key; no orphan box | P2-3c |
| Chaos, phase 4 | 5 cases × 20 repetitions; database drop 30 s; no orphan box within 60 s | P4-11 |
| Kernel fan-out wait | 45 min deadline with an iteration cap; a missing run fails | ADR 0021 point 6 |
| Kernel contract nightly | 02:30 UTC | decisions.md part c |
| Platform release numbers | `YYYY.M.N` | P1-45 (proposed) |
| API version life | ≥ 12 months after its successor | design 6.11 |
| Setup target | first answer within 15 minutes on a clean VM | design 4; P3-11 |
| UI budgets / API read p95 | ≤ 300 KB gzip initial JS, first load ≤ 2.5 s / ≤ 200 ms | decisions.md part c (rules.md *Budgets*, P1-40) |
| Events through ingress (Kubernetes) | p95 ≤ 1 s with three `api` pods; SSE 10 min with no cut; keep-alive comment every 15 s | ADR 0015 gate 5; P6-4b |
| Remote runner kill | resumed elsewhere or failed `runner_offline` within 60 s; never `running` after 120 s | P6-1r, P6-3c |
| Factory push retries | up to 3, never force | phase 6 Review Focus 1 |
| Side-by-side period | 10 real factory issues recorded | P6-5 |
| Images | uv 0.12.19; Postgres 16 (`pgvector/pgvector:0.8.0-pg16` from phase 3) | phase 1 Global Constraints; P3-12 |

## 6. Decisions that bind it

| Id | One line |
|---|---|
| ADR 0021 | `release.yaml` pins every piece by digest; generated compose and Helm with drift checks; release = tag on a manifest that passed the gate; kernel fan-out (nightly fallback until the Apps); propose-release; two Apps (glue#43). |
| ADR 0012 | First real install in phase 6 with a Helm chart; managed-Postgres probe (done, PASS) and a one-day cluster probe (D7); the spend is an open decision. |
| ADR 0010 points 4, 7a, 8, 9 | Migrate step only with the owner login; `oaf_maint` operator-held; pre-upgrade dry run; previous release's contract tests against the new schema. |
| ADR 0020 points 1, 3, 5, 8 | Internal listeners on internal networks only; one service token each; encryption between hosts (WireGuard in P2-12, CNI in phase 6; the pick written by P6-4c); addresses from the deployment. |
| ADR 0019 points 3, 4 | Per-run networks, `NET_RAW` dropped; Kubernetes box egress only to the broker. |
| ADR 0016 point 10 | Master-key volume apart from the database volume and backups. |
| ADR 0011 points 1, 6 | Released OpenAPI documents pinned; downstream regeneration as a second line of defence. |
| ADR 0015 gate 5 | Event latency through an ingress measured on Kubernetes (P6-4b). |
| ADR 0017, 0022 | Remote runners: outbound-only mutual TLS; the program pinned by commit sha until go-public. |
| ADR 0018 | Signed bundles; the app-runtime clean-host run (P5-7d). |
| ADR 0004 | Code containers under the restricted Pod Security Standard with a PID limit (Helm). |
| Ruling L62 / T8 | The contract consistency scripts run in this repository's CI from phase 1. |
| Ruling L1 | Lanes in different repositories run in parallel. |
| Ruling T2 | Separate-hosts topology is a phase 2 gate (P2-12). |
| Phase 1 Ruling I3 | `auth` and `runner` are reached through the gateway's forwards, so only `api` and `ui` publish ports. |
| Phase 1 Ruling I11 | The contract scripts already on the plan branch are used as they are. |
| Phase 6 G21 | `factory/` carries its own Apache-2.0 `LICENSE` (pending D12). |
| Phase 6 G24, G25 | No merge step; private `oaf-…` targets only. |
| Phase 6 G8, G10, G27 | Encrypting CNI checked fail-closed; hosted master key as a file on a dedicated volume; kind runs the same tests if the cluster probe never ran. |

## 7. Open questions touching this repository

1. **No `pyproject.toml` here yet** although P1-37, P1-45, P2-3c, P6-1 onward run `uv run pytest`. The
   first of those tasks adds it.
2. **Where the integration suite runs** (GitHub-hosted runners or the fleet's machines) — ADR 0021
   *What this does not settle*; the plans use the self-hosted `heavy` runner.
3. **Contract tests for `oaf-ui`** against kernel changes — ADR 0021 leaves them open (the generated
   client is its contract).
4. **The two ADR 0021 Apps** (glue#43) and the remaining branch rules of point 10 are maintainer actions;
   until then the nightly fallback with the manual tag gate is the mechanism.
5. **D1** (glue#42): whether compose gains a `sweeper` service with its own login (P1-27 amendment A3(b)).
6. **D2** (glue#44): a read-only "last upgrade check" screen, or commands only — changes P2-0h's M17
   amendment and the operator guide.
7. **D7**: the one-day DOKS probe (P5-13) runs only once its spend is approved; if declined, P6-4c carries
   the risk.
8. **D8, D9, D10, D11, D12** (glue#50–54): the factory's GitHub App, the cluster's shape and cost, the
   hosted master key without a KMS, retiring a legacy internal service, the factory templates'
   licence and home.
9. **D14** (glue#55): who merges phase 1 and later pull requests — P1-41 writes the answer.
10. **glue#41, glue#39:** required checks on every repository with code; pinning third-party Actions to
    commit SHAs.
11. **Release numbering** `YYYY.M.N` is a proposed value until P1-45 merges.
12. **D6** (glue#48) shapes P5-0's text (M14 joins design 6.3's out-of-run users or uses a box run) and
    phase 6's system run (G28).
