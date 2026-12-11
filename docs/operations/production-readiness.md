# Production readiness

Released installs use the signing root and workflow image pinned by the
[release manifest](../../release.yaml). This page explains how those differ from test fixtures
and what to verify before deploying. Configure inbound mail only if you intend to receive email.

## 1. The platform root

**What a test install does.** `scripts/first_run.sh`, in its default mode
(`OAF_FIRSTRUN_PLATFORM_ROOT=dev`), makes a throwaway Ed25519 platform root for each run. The key
is made, used and discarded inside one container with no network: it is never a file, an argument,
an output or a log line. That container signs `oaf/builtin` and `oaf/assistant` with it, and the
run's compose file pins the throwaway root's public fingerprint instead of the one in
`release.yaml`. The next run has a different root, and nothing outside that run trusts it.

**What production must do instead.** Use the real platform root, created once by the owner, with
the steps on
[OpenAgenticFramework#77](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/77):

1. Generate the Ed25519 key on the owner's machine, readable only by the owner.
2. Read its public fingerprint (`sha256:<64 hex>`).
3. Store the private key as the secret `OAF_PLATFORM_ROOT_KEY` in oaf-box's `release` environment.
4. Store the fingerprint as oaf-box's repository variable `OAF_PLATFORM_ROOT_FINGERPRINT`.
5. Back the key up offline and remove the local copy.

Then `release.yaml` replaces the all-zero `platform_root_fingerprint` with that fingerprint, and
installs run with `OAF_FIRSTRUN_PLATFORM_ROOT=release`. If the key is ever lost, a new root means a
new fingerprint, and every install pinned to the old one has to be told.

## 2. The workflow box image

**What a test install does.** Every data, code and tool node in a workflow runs in the workflow box,
and its image carries `oaf/builtin` signed by the platform root; its entry point refuses any other
root. With the throwaway root of section 1, `scripts/first_run.sh` also builds that image on the
test machine: from oaf-box's `images/workflow/Dockerfile`, at the oaf-box commit `release.yaml`
pins for its `box` piece, with the `oaf/builtin` the throwaway root signed. The image gets a local
name, `oaf-workflow-dev:<project>`, and is pinned as that run's `box-workflow` piece (the
orchestrator's `OAF_WORKFLOW_IMAGE` and the runner's allowlist). It is pushed nowhere, and the run's
teardown removes it.

This happens by default for the phase 3 and phase 4 suites, the workflow chaos suite and a kept
install (`OAF_FIRSTRUN_KEEP=1`), and never in CI. `OAF_FIRSTRUN_WORKFLOW_BOX=build` or `skip`
chooses explicitly. The build needs Docker's containerd image store, because the orchestrator takes
the image only by digest. oaf-box and oaf-kernel are fetched over https, so no key is needed. If
the build fails, the run stops with the end of the build log.

**What production must do instead.** Publish the first signed oaf-box release after section 1 is
done. oaf-box's `release.yml` runs on a published release: it signs `oaf/builtin` and
`oaf/assistant` with the real root and pushes the `oaf-box` and `oaf-workflow` images to the private
registry by digest. Then one change to `release.yaml` pins `oaf-workflow` as the `box-workflow`
piece, alongside the real fingerprint
([OpenAgenticFramework#506](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/506)).
A production install never builds an image; it pulls what `release.yaml` pins.

## 3. Inbound email

**What a test install does.** The install's own inbound-mail listener (`triggers-smtp`, the
`inbound-email` Compose profile) receives test mail on a local port. No domain and no DNS are
involved.

**What production must do instead — nothing, unless the operator chooses to.**
**The platform supplies no mailbox and no mail domain**, on a hosted install or a self-hosted one
(decision D5, answered 2026-12-03,
[OpenAgenticFramework#47](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/47)).
Inbound email stays **off**, its Compose profile unstarted, and an install is production-ready
without it. `openagenticframework.com` is the project's identity, not a mail host: nothing receives
mail there and nothing should be made to.

So this section is not a prerequisite. It is **what an operator who wants inbound email has to do
on their own domain**, and every item below is theirs:

- A **mail domain they own**, set as the install's mail domain below. Trigger addresses are always
  `<local part>@in.<mail domain>` — the `in.` label is fixed by the contract and is not optional — so
  with `example.com` configured, mail arrives for `in.example.com`.
- An **MX record on `in.<mail domain>`**, naming the host that receives the mail, for example
  `in.example.com. MX 10 mx.example.com.` **Not on the bare domain**: an MX there receives nothing a
  trigger address uses, and it would divert all other mail for that name.
- An **A record** (and an **AAAA record** if the host has IPv6) for that host name, pointing at the
  server running `triggers-smtp`.
- **Port 25** open to the internet on that server and published by the install
  (`OAF_SMTP_PORT=25`, `OAF_BIND_ADDR` set to an address the internet reaches).
- The mail domain set on the install (`PUT /v1/operator/inbound-email`); until then every recipient
  is refused.
- **The listener actually started**, with the `inbound-email` Compose profile. It is off by default
  and publishing port 25 does not start it, so this step is easy to miss and nothing else here
  reveals it.
- A **known trigger address to test with**. An unknown local part is refused with SMTP 550 even
  after the domain is set and the listener is up, so a test to an invented address proves nothing.
- Somebody who watches that traffic: mail to a public address attracts spam.

**Note on credentials.** This path takes **no mailbox credential**. Mail is *delivered* to the
listener, so there is nothing for the install to sign in to. D5's "operator supplies address,
username, password and port" describes configuring their own mail service, which is a separate
thing from this listener. Internally the intake job still runs under its own `job` credential
(M11 section 2) — that is the platform's, not the operator's.

## 4. The tester session

**What a test install does.** The maintainers run the tester flow themselves: a strict end-to-end in a
browser on another machine on the same network as the install, with real UI actions only and no
workarounds, recorded on
[OpenAgenticFramework#85](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/85).

**What production must do instead.** A real non-technical person builds and runs an agent and a
workflow unaided, as the human checks require
([OpenAgenticFramework#80](https://github.com/OpenAgenticFramework/OpenAgenticFramework/issues/80),
and exit check E3 on #85). Their session is written up and reviewed before launch.

## 5. The public address and certificate

**What a test install does.** It answers on `http://localhost` and needs no certificate.

**What production must do instead.** Follow
[Reach it at a real address over HTTPS](public-address.md), and verify:

- **The certificate.** With the `tls` profile and `OAF_PUBLIC_DOMAIN` set to a public name, the proxy
  gets and renews it over HTTP-01, which needs host port 80 reachable from the internet. It cannot
  issue on a private network. Check `https://<name>/readyz` answers 200 with a certificate your
  browser trusts, and that the certificate volume is part of what you keep when you move host.
- **The origins.** They were set with `https://` before the first administrator was created. They
  are recorded then and cannot be corrected from the environment afterwards.
- **`OAF_TRUSTED_PROXIES`.** Set to the proxy's range. Behind a proxy with it empty, the whole
  install shares one limit of 60 unauthenticated requests a minute, including sign-in.
- **A backup schedule.** `scripts/backup_to_spaces.sh` takes a set, uploads it to object storage,
  confirms the objects arrived, then removes the local copy. It runs on the host from a timer you own
  ([Backup and restore](backup-restore.md#taking-the-set-off-the-host-scriptsbackup_to_spacessh)).
  Run the restore drill at least once.
- **Master keys on one host.** The install's master keys live on the single host that runs it. Losing
  that host and its backup loses every stored secret. State this to every customer of the install.
- **Invite links are hand-relayed** until outbound SMTP is configured ([Email](email.md)). Nothing
  sends them; whoever invites a person copies the link to them.

## Checklist

- [ ] Real platform root created, stored in oaf-box's `release` environment, backed up offline (#77).
- [ ] Verify that the selected release pins the expected `platform_root_fingerprint`.
- [ ] Verify that the selected release pins the signed `box-workflow` image.
- [ ] Installs run with `OAF_FIRSTRUN_PLATFORM_ROOT=release`, and the phase 4 exit passes that way.
- [ ] If inbound mail is enabled, verify MX and A/AAAA records for the inbound domain in place, port 25 open, mail domain set (#47).
- [ ] `https://<name>/readyz` answers 200 over a trusted certificate; `OAF_TRUSTED_PROXIES` is set if a proxy fronts the API.
- [ ] Origins were set with `https://` before setup; a scheduled backup is running and a restore drill has passed.
- [ ] Customers of this install know the master keys live on one host and that invite links are relayed by hand until SMTP is set.
- [ ] A real non-technical tester session written up (#80, #85 E3).
