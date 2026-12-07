# ADR 0021: Release manifest and cross-repo CI

> **Amended 2026-10-29 by the architecture document** ([`../README.md`](../README.md)): the organization has been on the GitHub Team plan since 2026-10-29 (issue OpenAgenticFramework#7
> closed; `main` protected in all thirteen repositories, direct push refused, verified). Point 10's
> remaining preconditions (CODEOWNERS review on `dependents.yaml` and workflows, the tag ruleset, no App
> on a bypass list) are not yet verified, and the two Apps are not yet created.

## Status

**Accepted on approval of the architecture document (approved 2026-10-29, merged as #31), conditional on point 10 before either App is
installed** (phase 0, 2026-10-29; revised 2026-10-29 in fix rounds 1–4). Settled without a spike. Points 6 and 8 need two GitHub Apps that
an organization owner creates, and **neither is installed until branch rules are active on every
repository it is installed on**. The Team plan this needs is in place since 2026-10-29 (issue
OpenAgenticFramework#7 closed); the rest of point 10 and the Apps themselves are not yet done. Until
then the nightly fallback of point 7 stands.

## Question

The platform is a set of `oaf-…` repositories, each releasing on its own (8.5). What file says which
versions make up a platform release, how is that exact set tested before it is called a release, and
how does a contract change in `oaf-kernel` run every dependent repository's contract tests, given that
the repositories are private and a workflow in one repository cannot start or read another's without a
credential?

## Must satisfy (verbatim)

From design section 12, "Release manifest and cross-repo CI":

> One file pins every piece; the integration suite runs on the exact set before a release; a contract change in `oaf-kernel` triggers every dependent repository's contract tests

Related lines (8.5): "A release exists only after the integration tests here pass on that exact set.
`docker compose up` uses the manifest." "A contract change is a kernel release, reviewed as a design
change." Publishing is from private repositories and a private registry until go-public, then PyPI
and npm through trusted publishing.

## Today

Dependent repositories read the private `oaf-kernel` package with a read-only deploy key whose private
half is the organization secret `OAF_KERNEL_DEPLOY_KEY`. A deploy key gives Git read access to
one repository; it cannot start workflows or report results anywhere.

## Options considered

1. **One `release.yaml` in the glue repository, plus a dispatch from `oaf-kernel` to its dependents**
   (chosen, with point 7's fallback). Explicit, reviewable, one place to look. Needs a cross-repository
   credential for the dispatch.
2. **A Renovate-style bot bumping pins** (Renovate is AGPL-3.0; Dependabot is GitHub's service).
   Opens pin-bump PRs after a kernel release, and each PR runs the dependent's tests. But it reacts
   **after** the kernel is released, so a breaking contract change is found once it is already a
   release; and how well either handles Python dependencies pinned to a private Git tag I am not sure.
   It also needs a credential to read the private kernel. Kept as a possible pin-bump tool only.
3. **A monorepo.** Rejected by design 8.5.

## Decision

**`release.yaml` in the glue repository pins every piece by version and image digest; a release is a
tag on the glue repository whose `release.yaml` passed the integration suite; every `oaf-kernel` pull
request runs every dependent's contract tests against that kernel commit, through a dispatch-only
GitHub App, and fails closed if any dependent does not report; pin bumps come from a second App whose
key only `main` and tags can use.**

1. **The file.** `release.yaml` lists, for each piece: package name and exact version, image
   reference **by digest** (private registry until go-public), and the `oaf-kernel` version it was
   built against. Also: the remote-runner version (ADR 0022), the UI build, the minimum version a
   remote runner may run, and the manifest version of bundles this release writes (ADR 0018).
2. **One kernel per release.** CI on the glue repository refuses a `release.yaml` whose pieces were
   built against different `oaf-kernel` majors, and warns on different minors.
3. **Generated, not hand-kept.** `compose.yaml` and the Helm values (ADR 0012) are generated from
   `release.yaml` by a script in the glue repository, and committed. A CI check regenerates them and
   fails on any difference, so `docker compose up` always runs exactly the pinned set.
4. **Proposing a release.** A workflow in the glue repository opens a pull request that bumps
   `release.yaml` to the latest released version of each piece (or the ones named). Nobody edits
   digests by hand.
5. **The release gate.** On that pull request, the integration suite runs against **the exact
   digests**: `docker compose up` from the generated file on a clean runner; the cross-repository
   integration tests; the restore drill (6.15); an upgrade from the previous release with the
   pre-upgrade dry run (ADR 0010); and the previous release's contract tests against the new schema
   (ADR 0010 point 9). Merging requires it green; the merge is tagged as the release. Each piece's own
   release (package and image) is separate and earlier; a platform release only selects them.
6. **Kernel changes run every dependent's contract tests, before merge.** On every `oaf-kernel`
   pull request (and every kernel release tag):
   - a workflow mints an installation token from the **dispatch-only App** (point 9: `actions: write`
     and nothing else; installed on the dependent repositories only). It starts dependents' workflows
     and reads their run results; it can read no code and open no pull request;
   - the dependent list is `dependents.yaml` in `oaf-kernel` itself (the App cannot read the glue
     repository). The glue repository's CI checks that this list equals the pieces with an
     `oaf-kernel` dependency in `release.yaml` (reading `oaf-kernel` with the deploy key), so the two
     cannot drift. The fan-out uses the **union of the list at the base commit and the list at the
     head** (for `merge_group`, the queue's base), so a pull request that removes a dependent still
     tests it and the removal takes effect only after merge; CODEOWNERS with required code-owner
     review covers `dependents.yaml` and `.github/workflows/**` in `oaf-kernel` (available with the
     branch rules of point 10). The workflow starts each listed dependent's `kernel-contract.yml` with
     `workflow_dispatch`, passing the kernel commit;
   - each dependent's `kernel-contract.yml` declares `run-name: kernel-contract <kernel sha>`, so the
     kernel workflow **correlates runs by that name** (exact sha), never by "the latest run";
   - each dependent installs that kernel commit **in place of its pin**, reading it with the
     read-only deploy key, without changing its pin, and runs its contract tests;
   - the kernel workflow waits with a deadline (45 minutes) and an iteration cap, and **knows how many
     results to expect**: it passes only when every dependent in the list has a completed run for that
     commit and all succeeded. A missing or still-pending run at the deadline is a failure, not a pass;
   - this check is required on `oaf-kernel`'s `main`;
   - **while private**, `oaf-kernel` pull-request workflows run only for branches inside the
     organization (forking the private repository is disabled), so only organization members' code
     runs with the dispatch App's key, whose reach is stated in point 9;
   - **after go-public**, pull requests from forks never run with secrets: the fan-out runs on pushes
     to `main`, release tags and the merge queue (`merge_group`), never on `pull_request_target`. An
     outside contributor's pull request gets the fan-out when a maintainer puts it in the merge queue.
7. **Fallback until the Apps exist.** Each dependent runs `kernel-contract.yml` nightly against
   `oaf-kernel`'s `main`, using `OAF_KERNEL_DEPLOY_KEY` for read access. This meets the clause a day
   late, not before merge, and is documented as such until point 6 is live. **While the fallback is
   live, a kernel release tag is gated on a green nightly run of every dependent for that exact
   commit**. A scheduled run has no input to name, so each nightly job **writes the kernel sha it
   resolved and installed into its job summary**, and the gate compares that recorded sha with the
   commit being tagged (not the `run-name`). With no cross-repository token, the gate is a
   checklist step the person tagging must complete by linking each run; it becomes automatic with the
   dispatch App.
8. **Pin bumps.** After a kernel release, a workflow on the release tag uses the **pin-bump App**'s
   installation token to push a bump branch to each dependent and open the pin-bump pull request. A
   pull request opened with a repository's own `GITHUB_TOKEN` does not trigger workflow runs, so the
   dependent's tests would never run on it; one opened with an App token does. **The pin-bump App
   cannot merge:** branch rules on every dependent restrict merging to people, and the App is on no
   bypass list. A pin-bump pull request is reviewed and merged like any other. (A small own workflow; option 2's bot may
   replace it later.) A contract change is a kernel
   **major** version only when it breaks callers; additive changes are minor.
9. **Credentials.** Two credentials, each with one job:
   - **Reading the kernel:** dependents keep using the **read-only deploy key**, held as the
     organization secret `OAF_KERNEL_DEPLOY_KEY`, before and after the App exists. It grants Git read
     on `oaf-kernel` only.
   - **Fan-out: the dispatch-only App.** Permissions `actions: write` and the mandatory
     `metadata: read`, nothing else. Installed on the dependent repositories only. Its key is an
     `oaf-kernel` secret available to pull-request workflows (point 6 says which). **What a leaked key
     can do, accurately:** in every dependent, dispatch any `workflow_dispatch` workflow on any ref
     with any inputs, read run logs and artifacts, cancel and delete runs, delete caches, and disable
     or enable workflows. It cannot read or change repository contents or open pull requests.
     Therefore **no dependent's publish or release workflow is `workflow_dispatch`-triggered**, or, if
     one must be, it runs in an environment with required reviewers, so a leaked dispatch key cannot
     publish anything. Workflows must not write secrets to logs or artifacts.
   - **Pin bumps: the pin-bump App.** Permissions `contents: write`, `pull_requests: write` and
     `metadata: read`. Installed on the dependent repositories only. Its key lives in a **GitHub
     environment on `oaf-kernel` whose deployment rule admits only `main` and release tags and which
     has required reviewers**, so no pull-request workflow can read it and every use is approved by a
     person. Admitting tags by name is safe only because a **tag ruleset** restricts creating tags of
     the release pattern to release managers (point 10); otherwise anyone able to push such a tag could
     run their own workflow file in the environment. It cannot merge (point 8).
   - **Neither App reads the kernel**: neither is installed on `oaf-kernel`, so that is outside their
     reach, not merely outside their use. Both are separate from the factory's App of phase 6.
   - **Proposing a release: the glue repository's own `GITHUB_TOKEN`.** *(Added 2026-11-04 by
     Phase 1 Task 45, OpenAgenticFramework#68.)* `.github/workflows/propose-release.yml` uses no
     App and no secret of its own: its job token pushes a branch and opens a pull request, and it
     never merges, tags or publishes. What limits who can use that token, and only this: the
     workflow is `workflow_dispatch` only, which needs write access to the repository; the job runs
     only when dispatched from `main` (its `if:`); and it runs in the `release-proposal` environment,
     whose deployment-branch rule admits `main` only. That environment has **no required reviewers**
     today. They are added if the repository's plan supports them; until then nothing may claim them.
   No personal access tokens. After go-public, the kernel is read from PyPI and the deploy key is
   retired.
10. **Precondition: branch rules before Apps.** Neither App is installed until branch protection or
    rulesets are **active on every repository it would be installed on**: `main` protected, merging
    restricted to people, no App on a bypass list, CODEOWNERS review required on `oaf-kernel`'s
    `dependents.yaml` and workflows, and on `oaf-kernel` a **tag ruleset** restricting creation of
    release-pattern tags to release managers. On private repositories that needs the **GitHub
    Team plan**, which the organization has had since 2026-10-29 (issue OpenAgenticFramework#7, closed;
    amended 2026-10-29). Until the rest of this point is met
    the nightly fallback of point 7, with its tag gate, is the mechanism, and this ADR says so rather
    than treating point 6 as live.

## How the decision meets each clause

| Clause | How |
|---|---|
| One file pins every piece | `release.yaml`, with versions and digests; `compose.yaml` and Helm values generated from it and checked (points 1, 3) |
| the integration suite runs on the exact set before a release | The release pull request runs the suite on the pinned digests; the tag follows the merge (point 5) |
| a contract change in `oaf-kernel` triggers every dependent repository's contract tests | Every kernel pull request and release dispatches each dependent's contract tests and fails closed on a missing result (point 6); nightly fallback until both Apps can be installed after the Team plan (points 7, 10) |
| `docker compose up` uses the manifest (8.5) | The generated `compose.yaml` (point 3) |
| Trusted publishing after go-public (8.5) | Unchanged; the deploy key is retired then and the fan-out runs only from trusted contexts (points 6, 9) |

## What this does not settle

- **Creating the two Apps is an organization-owner action**, after the Team plan (#7) and the branch
  rules of point 10. An organization owner creates and installs them; phase 6's factory App is a
  third, separate one.
- Where the integration suite runs (GitHub-hosted runners or the fleet's machines); it needs Docker
  and enough memory for every service.
- ~~Release numbering of the platform itself (calendar or semantic).~~ Settled 2026-11-04, see
  *Platform release numbers* below.
- Contract tests for the UI (`oaf-ui`) against kernel changes; the generated client (ADR 0011) is its
  contract.

## Platform release numbers

> **Added 2026-11-04 by Phase 1 Task 45** (OpenAgenticFramework#68), taking the proposed value of
> [`decisions.md`](../../overview/decisions.md) (*Platform release numbers*, `YYYY.M.N`).

- A platform release is numbered **`YYYY.M.N`**: the calendar year, the calendar month with no
  leading zero, then a counter that starts at 1 in each month (`2026.11.1`, `2026.11.2`,
  `2026.12.1`). It is a calendar number, not a semantic one: a platform release only selects
  pieces (point 5), and each piece's own version says what kind of change it carries.
- The tag on the glue repository is **`v` plus the number** (`v2026.11.1`), so the release gate's
  "previous release" (`git tag -l 'v*'`) finds it.
- The propose-release workflow (point 4, `.github/workflows/propose-release.yml`, running
  `scripts/propose_release.py`) names the next number from the month of the run and the tags that
  exist, and puts it in the pull request's title. It does not write the number into
  `release.yaml` and it does not tag; the person who merges tags the merge. A proposal changes only
  versions and digests in `release.yaml` and checks that it did.

## Consequences

- **Glue repository:** `release.yaml`, the generator and its drift check, the propose-release workflow,
  the integration suite, restore drill and upgrade test as required checks, and the release tag.
- **`oaf-kernel`:** `dependents.yaml`; the fan-out workflow and its required aggregate check; the
  pin-bump workflow on tags, using the `main`-and-tags environment.
- **Every dependent repository:** a `kernel-contract.yml` that accepts a kernel commit by
  `workflow_dispatch`, names a dispatched run with the kernel sha, runs nightly and records the
  resolved sha in its job summary; its `oaf-kernel` pin.
- **Organization:** the Team plan (#7) and branch rules first; then two Apps (dispatch-only, pin-bump),
  installed on the dependents only; forking of private repositories disabled;
  `OAF_KERNEL_DEPLOY_KEY` stays as the read credential until go-public.
