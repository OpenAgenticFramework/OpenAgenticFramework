<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright 2026 AInvirion - Xpertians -->

# Scanning the images we ship

`release.yaml` pins every image an installation runs, by digest. This scans those, on your own
machine:

    python3 -I scripts/scan_release_images.py
    python3 -I scripts/scan_release_images.py --baseline security/image-baseline.json

Needs a Docker daemon and pulls each pinned image. The first run downloads an advisory database.

## It is deliberately not a CI job

A scan answers differently from one day to the next with no commit in between, because the advisory
database moves and our pins do not. As a required check that arrives as somebody's unrelated pull
request going red for something they did not touch and cannot fix, which teaches people to re-run
the job instead of reading it. So an operator runs it, and the output is for a person.

## Read the FIXABLE column, not the total

A total on its own barely distinguishes anything. A current base with no patch published and a dead
base with every patch published can show the same number, and only the second is ours.

`FIXABLE` counts findings with a fixed version published that the image does not carry. That is what
a rebuild or a base bump would actually remove, and a high count is the signature of a base that has
stopped receiving updates or of an image nobody has rebuilt.

Measured 2026-12-18, which is why the column exists: the UI on an end-of-life Alpine showed 62
findings with **all 62** fixable, while the API on current Debian showed 19 with **5**. Comparable
totals, opposite meaning.

## The baseline is a ratchet

`security/image-baseline.json` records the fixable count per piece. The run fails if any piece is
worse than its baseline, and says nothing when a count falls. It is deliberately not zero: a check
that is red on the day it lands is a check somebody deletes.

It is keyed by **piece** — `api`, `ui`, `postgres` — and not by digest, because every release
re-pins digests and a digest-keyed baseline would report every image as unscanned on the next
release. A piece in the baseline that a run did not scan is an error, not a pass: it means nobody
looked at something the baseline says exists.

Update it with `--write-baseline` after a bump that genuinely lowers a count. It refuses to write
one from a run that could not scan every image, and equally from a run that did not *look* at every
image — a `--only` run, or one where nothing produced a row. The file is replaced rather than
merged, so a piece left out of it would lose its allowance in silence.

## What it cannot tell you

It reads package databases. `busybox` is a static binary with no package database, so no package
scanner can speak about it and a fault in the binary itself would not appear. It is listed every run
for that reason rather than quietly counted as clean.

It says nothing about our own code, only about the packages in the images.

It counts **advisories, not vulnerable packages**. One advisory reported against three packages in
one image is one finding here. So a base bump that leaves the same advisory affecting one more
package moves no number in this report, and the ratchet cannot see it.

## It is given no daemon access, and no network once the database is local

The scanner is a third-party container, so it never gets the Docker socket. Each image is exported
with `docker save` and mounted read-only; the scanner reads a file and never talks to the daemon.

Network is the one it does not always go without. The advisory database is downloaded at run time,
so when the local copy is absent, unreadable or over 48h old the scanner container is given `bridge`
for that run in order to refresh it — and that is the same run that scans the images. Once the
database is local and fresh it runs with `--network none`. Which of the two happened is printed at
the top of every run, so read that line rather than assuming the offline case.

The scanner image itself is pinned by digest, for the same reason this script exists. Pinning it does
not freeze the advisory data: the database is downloaded at run time into the cache and is not baked
into the image, so the two move independently. Bump both halves of the pin deliberately.

This costs time and disk. Every image is written out before it is read, so a full run takes over ten
minutes and needs room under `TMPDIR` for the largest image uncompressed. That is an acceptable price
for something an operator runs on purpose, and it is another reason this is not a CI job.
