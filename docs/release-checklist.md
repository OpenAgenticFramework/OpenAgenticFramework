# Release checklist

A release is a tag on `main`, made by a maintainer, after every line below holds for the commit being
tagged. The release gate (`.github/workflows/release-gate.yml`, `scripts/release_gate.sh`) runs the
automated lines; the rest are a maintainer's.

## Before the gate

- [ ] `release.yaml` pins every piece by digest, each digest read from its image run's build log or
      the registry (never typed), with the image run and the commit named beside it.
- [ ] `compose.yaml` is regenerated (`python3 -I scripts/gen_compose.py release.yaml > compose.yaml`)
      and CI's compose-drift job passes.
- [ ] One oaf-kernel major across the release (`scripts/check_kernel_major.py`), and every kernel
      piece's repository is in oaf-kernel's `dependents.yaml` (CI's Dependents job).
- [ ] Every private image the release pins can be read by this repository's `GITHUB_TOKEN`: a new
      package needs this repository added to its Actions access before the gate can pull it.

## The gate

Run it on the branch to be released: `gh workflow run release-gate.yml --ref <branch>`. Every line
must print `PASS`; `NOT RUN` fails the gate like `FAIL`.

When the release also needs the chaos suite (below), start both at once. They are in separate lanes
on the runner host and run side by side, so the wait is the longer of the two, not their sum. A
chaos run on the release branch cancels a scheduled chaos run that is queued or running; when that
happens, run the full chaos on `main` again after the tag (see the last item in this section).

- [ ] `platform-packages` (`scripts/check_platform_packages.sh`, OpenAgenticFramework#731): the
      signed `oaf/builtin` and `oaf/assistant` in the pinned api image are what the `box:` commit
      builds, are signed by the root `platform_root_fingerprint` names, and are present whenever it
      is set; each rule's live planted control must fail. A PASS with the fingerprint unset says
      the installer installs nothing: no evidence the assistant works.
- [ ] `image-kernels` (`scripts/check_image_kernels.py`): the oaf-kernel installed in every pinned
      image is the one `release.yaml` declares for it, and is not older than `kernel_floor`. An
      image whose kernel cannot be read fails. The `box` piece has no image, so the line says it
      was not checked.
- [ ] `compose up on the exact pins`: the smoke, including the repo slice E2E and the diagnostic run
      E2E on fresh installs, both through setup step 6 (the runner check).
- [ ] `restore drill`: `oaf-admin restore-drill` on a throwaway install.
- [ ] `upgrade from the previous release`: the previous release's install, this release's bootstrap
      on it, then `oaf-admin upgrade-check` on a copy. The previous release is the newest release
      tag (`v20*`) before the commit being gated, also when both pin the same oaf-api X.Y.Z. The
      line names both releases and their oaf-api builds, and says so when the build is the same and
      no api migration was crossed. `NOT RUN` with a reason means that tag could not be used: no
      tag in the checkout, no readable `release.yaml`, or a later oaf-api. `OAF_GATE_PREV_REF`
      names another ref to start from, under the same checks. It is brought up as its
      customers run it: kept, on **its own platform root** (`OAF_FIRSTRUN_PLATFORM_ROOT=release`),
      so it holds exactly the platform packages that release installs -- none while it pins the
      all-zeros root, its own signed ones once it pins a real root. Changed on 4 Dec 2026 (gate run
      47304022939, #590): it used to run on a per-run root, which stored a 27 Nov `oaf/builtin`
      built before oaf-box recorded released tool descriptors, and this release's install refused
      it -- an install no customer had. Upgrading a test install that stored such packages (a
      first-run install on its per-run root) is not covered and can refuse the same way. A
      previous release whose first run has no such option is run as before, and builds the
      workflow box image when its first run does: the gate's host then needs docker buildx and an
      SSH key that reads oaf-box and oaf-kernel, which the gate checks before that first run.
- [ ] **Read what that upgrade crossed.** The same line ends with `covers: …` — what changed between
      the two manifests inside a box (`box`, `engines`, `box-image`), or `covers: nothing`
      (ruling U6-6, OpenAgenticFramework#607). A PASS on a pair that crosses neither is **no evidence**
      that this release can be upgraded into across a new agent box or engine image. `NOT RUN … coverage
      unknown` means the gate could not tell, ran no upgrade and failed: fix the cause and rerun. When it says
      anything but `covers: nothing`, run the hand check in
      [Upgrade and rollback](operations/upgrade-rollback.md#when-the-new-release-changes-the-agent-box-or-an-engine-image)
      on a kept install before the tag: send the assistant one message and see it reply.
- [ ] **The chaos suite, when the release touches what it exercises.** If any of the orchestrator,
      runner, box, box images or engines pins moved since the previous release (or their migrations
      changed), run it on the release branch with 3 repetitions:
      `gh workflow run chaos.yml --ref <branch> -f repeat=3 -f workflow_repeat=3`. The negative
      control is caught, and every scenario and workflow case passes every repetition -- a defined
      end, no effect made twice, no orphan box. A release that moves only the api or the ui for
      other modules (accounts, workspaces, email, screens) skips this step and says so in its notes.
- [ ] **The latest full chaos run on `main` is green.** The weekly run (schedule in `chaos.yml`)
      keeps the full count, 10 repetitions per scenario and 20 per workflow case. It can be up to a
      week old; `gh workflow run chaos.yml --ref main` starts a new one. A failing run blocks the
      tag until it is understood and fixed, or a rerun passes.

## On a copy of the AInvirion install

- [ ] **The restore drill passes on a copy of the AInvirion install** before the release is tagged
      (design 4; audit G45). The gate's drill runs on a fresh install with seeded data; this one runs
      on real data, in its real size, on a copy that is thrown away afterwards: take a backup of the
      AInvirion install with `oaf-admin backup`, restore it onto a separate host or project, and run
      `oaf-admin restore-drill` there ([Backup and restore](operations/backup-restore.md#the-restore-drill)).
      Record the drill's report line and the backup's size and window in the release's notes.
- [ ] `oaf-admin upgrade-check --to <this release>` passes on that same copy.

## After the tag

- [ ] The release's notes name every piece's version and commit, and anything this release does not
      run (see [What the install runs](operations/services.md#what-this-release-does-not-run)).
