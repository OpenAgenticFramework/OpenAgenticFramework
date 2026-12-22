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

`FIXABLE` counts advisories where at least one affected package has a published fix the image does
not carry. A high count is the signature of a base that has stopped receiving updates or of an image
nobody has rebuilt.

Read it as *a rebuild would remove this exposure*, not *a rebuild would remove this advisory*. Where
one advisory affects several packages in an image and only some have a fix, rebuilding clears those
and the advisory stays — `caddy:2.10-alpine` reports `CVE-2026-116587` against `go-jose/v3` with no
fix published and against `go-jose/v4` fixed in 4.1.6.

Measured 2026-12-18, which is why the column exists: the UI on an end-of-life Alpine showed 62
findings with **all 62** fixable, while the API on current Debian showed 19 with **5**. Comparable
totals, opposite meaning.

## The baseline is a ratchet

`security/image-baseline.json` records the fixable count per piece. The run fails if any piece is
worse than its baseline, and says nothing when a count falls. It reports **every** problem it found
before choosing an exit status — a run with an unscannable image used to report only that, and never
the regression it had already measured. It is deliberately not zero: a check
that is red on the day it lands is a check somebody deletes.

It is keyed by **piece** — `api`, `ui`, `postgres` — and not by digest, because every release
re-pins digests and a digest-keyed baseline would report every image as unscanned on the next
release. A piece in the baseline that a run did not scan is an error, not a pass: it means nobody
looked at something the baseline says exists.

A piece with **no package database** is recorded as `null` rather than left out. Counting it as
looked-at and then omitting it is how an image the scanner cannot understand disappears from the
baseline during an otherwise complete write — coverage satisfied, key gone, nothing afterwards
saying the piece exists. A piece that *had* a count and can no longer be scanned is refused, not
quietly turned into `null`: that is a loss of coverage, not a new baseline.

Update it with `--write-baseline` after a bump that genuinely lowers a count. The file is replaced
rather than merged, so it refuses to write one:

- from a run that could not scan every image;
- from a run that produced nothing for a piece the release pins — which `--only` usually means, but
  the guard is about **coverage**, so a filter that happens to cover every piece is accepted;
- that would drop a piece the current file holds;
- that would **raise** an allowance. A baseline following the numbers upward is a record, not a
  ratchet, so a higher count names the pieces and refuses. Pass `--allow-worse` to accept them
  deliberately.

Every value must be a non-negative whole number or `null`, and no key may appear twice. Both are
checked before anything is compared against it:

- `1e999` is valid JSON that decodes to positive infinity, and **no finite count can ever exceed
  it** — so one edited value switches the ratchet off for that piece while the run still reports
  that nothing is worse. (`NaN` does the same by a different route: every comparison against it is
  false.)
- a duplicate key decodes to its **last** value, so `{"api": -1, "api": 100}` would leave the `-1`
  never validated and never compared against.

## What it cannot tell you

It reads package databases. `busybox` is a static binary with no package database, so no package
scanner can speak about it and a fault in the binary itself would not appear. It is listed every run
for that reason rather than quietly counted as clean.

It says nothing about our own code, only about the packages in the images.

It counts **advisories, not vulnerable packages**. One advisory reported against three packages in
one image is one finding here. So an image that picks up a second package affected by an advisory it
already carried moves `found` by nothing, and the ratchet cannot see that at all. It moves `FIXABLE`
only if the new package is the first of them with a fix published.

## It is given no daemon access, and network only to refresh its database

The scanner is a third-party container, so it never gets the Docker socket. Each image is exported
with `docker save` and mounted read-only; the scanner reads a file and never talks to the daemon.
That half is unconditional.

Network is not. The advisory database is downloaded at run time, so when the local copy is absent,
unreadable or **over 48h old** the scanner container is given `bridge` — and that is the same
container that scans the image, so the scan itself runs with network that run. Only a local database
newer than 48h gets `--network none`. Every run prints which of the two it is, as
`advisory database: <when>` plus, when it grants network, the two lines saying so.

The cache is mounted at the path passed to `--cache-dir`, so the directory this checks for freshness
is the directory the scanner writes its database to. Those were once one level apart, and the effect
was not an error: freshness simply read as *absent* on every run, `--network none` never held, and the
banner reported no local database over a current one.

The scanner image itself is pinned by digest, for the same reason this script exists. Pinning it does
not freeze the advisory data: the database is downloaded at run time into the cache and is not baked
into the image, so the two move independently. Bump both halves of the pin deliberately.

This costs time and disk. Every image is written out before it is read, so a full run takes over ten
minutes and needs room under `TMPDIR` for the largest image uncompressed. That is an acceptable price
for something an operator runs on purpose, and it is another reason this is not a CI job.
