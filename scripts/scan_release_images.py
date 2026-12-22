#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians
#
# Scan every image release.yaml pins for known vulnerabilities, on an operator's own machine.
#
#     python3 -I scripts/scan_release_images.py
#     python3 -I scripts/scan_release_images.py --baseline security/image-baseline.json
#
# ## Why this is not a CI job, by decision
#
# A scan gives a different answer every day without a commit in between, because the advisory
# database moves and ours does not. In CI that lands as an unrelated pull request going red for
# something its author did not touch and cannot fix, which teaches people to re-run the job rather
# than read it. So this runs when an operator asks it to, on a machine with a Docker daemon, and its
# output is for a person.
#
# ## What it reports, and why "fixable" is the number that matters
#
# A count of advisories on its own says very little: a current base with no patch available and a
# dead base with every patch available can show the same total. The second is ours to fix and the
# first is not. So the headline is how many advisories have a FIXED VERSION PUBLISHED, for at least
# one affected package, that the image does not carry. Read it as "a rebuild would remove this
# exposure", not "a rebuild would remove this advisory": where one advisory affects several packages
# and only some are fixed, a rebuild clears those and the advisory stays.
#
# Measured on 2026-12-18, which is why the column exists: oaf-ui on an end-of-life Alpine carried 62
# findings and ALL 62 had a published fix it could never receive, while oaf-api on current Debian
# carried 19 of which only 5 did. Same order of magnitude, opposite meaning.
#
# ## It refuses rather than reporting a comfortable zero
#
# Every way this can fail to look -- no daemon, an image it cannot pull, a scanner that exits
# non-zero, output it cannot parse -- is reported as COULD NOT SCAN and makes the whole run exit 2.
# The one exception is stated where it is made: an image with no package database at all is a
# permanent fact about that image rather than a failure to look, so it is reported every run and
# never counted as clean, but it does not fail the run.
# A scan that silently skips an image and prints no findings for it is indistinguishable from a
# clean one, and the clean reading is the one a reader keeps.

import argparse, fcntl, json, os, stat, subprocess, sys, datetime, pathlib, tempfile

# Pinned by digest, with the version beside it, for the same reason this script exists: an
# unpinned scanner is a third-party image we hand our machine to, and :latest means whatever was
# pushed to that tag most recently. Pinning the image does NOT freeze the advisory data -- the
# database is downloaded at run time into CACHE and is not baked into the image (verified: a fresh
# container with no cache mounted carries no database at all), so the two move independently.
# Bump deliberately: read the release notes, then `docker pull`, then update both halves.
TRIVY_VERSION = "0.77.0"
TRIVY = "aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36"
# Per-user and private. The advisory database decides every verdict this script
# prints, so a path another account can write is a path another account can plant a database in --
# and an empty database reports every image as clean, which is the most comfortable wrong answer
# available. It is created 0700 and checked before use.
CACHE = str(pathlib.Path(
    os.environ.get("XDG_CACHE_HOME") or (pathlib.Path.home() / ".cache")) / "oaf-trivy")
# Where the scanner keeps its cache INSIDE the container, mounted from CACHE and passed with
# --cache-dir rather than left to the scanner's default. The database's location is what decides
# whether this script believes it may scan with no network, so it is not a default somebody else
# gets to move.
#
# It was left to the default, and the default is `/root/.cache/trivy` while CACHE was mounted at
# `/root/.cache` -- so the database landed one directory deeper than the freshness check looked.
# What that broke is the NETWORK MODE: the predicate answered False every run, so the scanner was
# always granted `bridge` and `--network none` never held once. MAX_DB_AGE_HOURS decides that mode;
# it is not a refusal, and nothing anywhere refuses to run on a stale database.
# Measured on
# 2026-12-21: with a one-hour-old database on disk at CACHE/trivy/db/metadata.json, every run
# printed "no local database yet; this run will download one" and handed the scanner `bridge`.
# db_usable_offline() returned False on every run of every image for ever, which means the
# --network none claim never held: the predicate answered False on every run and the scanner was
# always granted network access. A guard whose failure mode is silence.
TRIVY_CACHE = "/root/.cache/trivy"
# A database older than this is not used offline: a stale one under-reports in silence, and
# under-reporting is indistinguishable from good news.
MAX_DB_AGE_HOURS = 48
# Worst-first, so a repeated advisory keeps its worst severity rather than its last one. Only
# CRITICAL and HIGH are requested, but an unknown string must not outrank a known one.
SEVERITY = {"CRITICAL": 2, "HIGH": 1}



def db_meta():
    """Where the advisory database's metadata lands on the host, given the mount above.

    A function rather than a constant computed at import: a constant is a SNAPSHOT of CACHE, so the
    two can disagree the moment CACHE is anything but what it was at import -- the same class of
    drift that having this path written out separately caused in the first place. Derived on each
    call, the mount and the freshness check cannot point at different directories, and the test
    beside this can prove it by moving CACHE.
    """
    return pathlib.Path(CACHE) / "db" / "metadata.json"


def run(cmd, timeout=1800):
    """Return (ok, stdout, stderr). Never raises: the caller decides what a failure means."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return False, "", f"timed out after {timeout}s"
    # UnicodeDecodeError is in here because text=True decodes, and a scanner emitting one
    # undecodable byte would otherwise raise straight through a docstring promising it does not.
    except (OSError, UnicodeDecodeError) as e:
        return False, "", str(e)


def images_from_release(path):
    """Every `image:` value in release.yaml, with the piece that names it.

    Derived by walking the parsed document rather than grepping for `image:`. A grep over this file
    returns the words `its` and `the` as image names, because the prose contains that word too.
    """
    import yaml

    doc = yaml.safe_load(path.read_text())

    def walk(node, where=""):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "image" and isinstance(value, str):
                    yield where, value
                else:
                    yield from walk(value, f"{where}.{key}" if where else key)
        elif isinstance(node, list):
            for i, value in enumerate(node):
                yield from walk(value, f"{where}[{i}]")

    # One image can be pinned by two pieces (box-ingestion reuses engines-minimal). Scan it once and
    # say which pieces carry it, rather than scanning it twice and reporting it as two problems.
    by_image = {}
    for where, image in walk(doc):
        by_image.setdefault(image, []).append(where)
    return by_image


def scan_one(image):
    """(findings, error). findings is None when the scan could not be performed at all."""
    ok, _, err = run(["docker", "pull", "-q", image], timeout=900)
    if not ok:
        return None, f"pull failed: {err.strip().splitlines()[-1] if err.strip() else 'no detail'}"
    # The image is handed over as a file rather than by mounting the Docker socket. The socket is
    # root on this machine: a scanner given it can start any container, read any image and write
    # anywhere, and nothing about running a scan needs that. `docker save` writes what we already
    # pulled, and the scanner reads it from a read-only mount with no daemon access at all.
    with tempfile.TemporaryDirectory(prefix="oaf-scan-") as tmp:
        tar = pathlib.Path(tmp) / "image.tar"
        ok, _, err = run(["docker", "save", "-o", str(tar), image], timeout=900)
        if not ok:
            return None, f"could not export the image: {err.strip().splitlines()[-1] if err.strip() else 'no detail'}"
        if not tar.exists() or tar.stat().st_size == 0:
            # An export that reports success and writes nothing would otherwise be scanned as an
            # empty image, which reads as clean.
            return None, "image export produced an empty file"
        ok, out, err = run([
            "docker", "run", "--rm", "--network", "none" if db_usable_offline() else "bridge",
            "-v", f"{tmp}:/scan:ro",
            "-v", f"{CACHE}:{TRIVY_CACHE}",
            TRIVY, "image", "--cache-dir", TRIVY_CACHE, "--scanners", "vuln",
            "--severity", "CRITICAL,HIGH",
            "--format", "json", "--timeout", "20m",
            "--input", "/scan/image.tar",
        ])
    if not ok:
        return None, f"scanner exited non-zero: {err.strip().splitlines()[-1] if err.strip() else 'no detail'}"
    try:
        doc = json.loads(out)
    except json.JSONDecodeError as e:
        return None, f"could not parse scanner output: {e}"
    # A clean count needs POSITIVE evidence that something was examined: a recognised OS family,
    # or at least one target the scanner reported on. Testing `Results is None` alone let
    # `{"Results": []}` -- and `{"Results": false}`, which `or []` flattens to the same thing --
    # through as an ordinary zero, so a structurally empty answer about an image nothing was read
    # from was indistinguishable from an image with nothing wrong in it. Measured: both returned
    # findings={} with no error.
    results = doc.get("Results")
    examined = bool(doc.get("Metadata", {}).get("OS")) or bool(
        results if isinstance(results, list) else False)
    if not examined:
        # Distinct from a failure to look. A static image such as busybox has no package database,
        # so a package scanner has nothing of its kind to read -- permanently, not today. It is
        # reported every run and never counted as clean, but it does not fail the run, because a
        # check that can never pass is a check somebody deletes.
        return "NO_PACKAGE_DB", None
    try:
        found = _count(results)
    except (KeyError, AttributeError, TypeError) as e:
        # Valid JSON in an unexpected shape. Uncaught, a record missing VulnerabilityID raised
        # KeyError out of main() and killed the whole run -- so nothing after this image was
        # scanned and the regressions already measured were never reported. "I could not read this
        # answer" is a refusal about ONE image, not a zero and not a crash.
        return None, f"scanner output has an unexpected shape: {type(e).__name__} {e}"
    return found, None


def _count(results):
    """Advisory id -> worst severity and whether any affected package has a published fix."""
    found = {}
    for result in results or []:
        for v in result.get("Vulnerabilities") or []:
            fix = v.get("FixedVersion") or ""
            prev = found.get(v["VulnerabilityID"])
            if prev is not None:
                # Both halves aggregate, and independently: an advisory counts as fixable when ANY
                # of its records carries a fix, and as severe as its WORST record. Taking either
                # from whichever record happened to arrive last made that number depend on the
                # scanner's output order, which is not a fact about the image.
                if fix and not prev["fixed_version"]:
                    prev["fixed_version"], prev["package"] = fix, v.get("PkgName")
                if SEVERITY.get(v["Severity"], 0) > SEVERITY.get(prev["severity"], 0):
                    prev["severity"] = v["Severity"]
                continue
            # One advisory is often reported against several packages in one image, and those
            # records do NOT agree about fixability. Measured on caddy:2.10-alpine: 125 records
            # collapse to 93 advisories, 26 advisories appear more than once, and
            # CVE-2026-116587 is reported against go-jose/v3 with no published fix and against
            # go-jose/v4 fixed in 4.1.6. Keyed by id alone with the last write winning, the same
            # image could report a different FIXABLE depending only on the order the scanner
            # emitted its records -- an order-dependent headline number. Keep whichever record
            # carries a fix, so the count is the same whichever order they arrive in.
            found[v["VulnerabilityID"]] = {
                "severity": v["Severity"],
                "package": v.get("PkgName"),
                "fixed_version": fix,
            }
    return found


def prepare_cache():
    """Create the cache private to this user, or say why it cannot be trusted.

    Returns an error string, or None when the directory is ours and private.
    """
    path = pathlib.Path(CACHE)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.mkdir(mode=0o700, exist_ok=True)
    except OSError as e:
        return f"could not create {path}: {e}"
    try:
        st = path.lstat()
    except OSError as e:
        return f"could not stat {path}: {e}"
    # lstat, not stat: a symlink is the case worth catching, and stat would follow it and report on
    # the target as though it were the directory itself.
    if stat.S_ISLNK(st.st_mode):
        return f"{path} is a symlink; refusing to read a database through it"
    if not stat.S_ISDIR(st.st_mode):
        return f"{path} is not a directory"
    if st.st_uid != os.getuid():
        return f"{path} is owned by uid {st.st_uid}, not by you ({os.getuid()})"
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return f"{path} is group- or world-writable (mode {stat.S_IMODE(st.st_mode):04o})"
    return None


def db_usable_offline():
    """True only when the database's own metadata parses and is fresh enough to rely on.

    The existence of a file is not evidence about its contents. This is what decides whether the
    scanner runs with no network, so getting it wrong means scanning against whatever is on disk.
    It reads the metadata and not the database itself: that the directory is ours and private is
    prepare_cache's question, answered before this is called.
    """
    meta = db_meta()
    if not meta.is_file():
        return False
    try:
        stamp = json.loads(meta.read_text()).get("UpdatedAt") or ""
        when = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (ValueError, TypeError, AttributeError, KeyError, json.JSONDecodeError, OSError):
        return False
    if when.tzinfo is None:
        # A naive timestamp cannot be compared with an aware one, and guessing a zone here would
        # decide a safety question by assumption.
        return False
    age = (datetime.datetime.now(datetime.timezone.utc) - when).total_seconds() / 3600
    return 0 <= age <= MAX_DB_AGE_HOURS


def db_age():
    """How old the advisory database is. A stale database gives a stale answer and says nothing."""
    meta = db_meta()
    if not meta.exists():
        return f"unknown (nothing at {meta}; this run will download one)"
    try:
        stamp = json.loads(meta.read_text()).get("UpdatedAt") or ""
        when = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        hours = (datetime.datetime.now(datetime.timezone.utc) - when).total_seconds() / 3600
        # Converted, not just labelled: an offset-bearing timestamp formatted as-is prints a
        # local wall clock with `UTC` beside it. The scanner writes `Z` today, so the label
        # happens to be right; it would stop being right without anything changing here.
        when = when.astimezone(datetime.timezone.utc)
        return f"{when:%Y-%m-%d %H:%M UTC} ({hours:.0f}h old)"
    except (ValueError, TypeError, AttributeError, KeyError, json.JSONDecodeError, OSError) as e:
        return f"unreadable ({e})"


def read_baseline(path):
    """(baseline, why). baseline is None when it cannot be trusted, and `why` says what is wrong.

    Every value decides whether a piece passes, so a value that is not a count is not a permissive
    default -- it is a comparison that silently never fires. `json.loads` accepts `NaN` and
    `Infinity`, and a plain JSON literal of `1e999` decodes to `inf` with no extension needed. No
    finite count can ever EXCEED positive infinity, and every comparison against `NaN` is false, so
    either one turns the ratchet off for that piece while the run still prints that nothing is
    worse. `True` is an `int` in Python, so booleans are excluded by name rather than by type, and
    a key given twice decodes to its last value, so the first is never seen at all.
    """
    def no_duplicates(pairs):
        # `{"api": -1, "api": 100}` decodes to the LAST value, so the first is never validated and
        # never compared against. Measured: that document passed with exit 0 and the -1 unseen.
        seen = set()
        for key, _ in pairs:
            if key in seen:
                raise ValueError(f"{key!r} appears more than once")
            seen.add(key)
        return dict(pairs)

    try:
        doc = json.loads(path.read_text(), object_pairs_hook=no_duplicates)
    except (json.JSONDecodeError, OSError, ValueError) as e:
        return None, f"it does not read as JSON ({e})"
    if not isinstance(doc, dict):
        return None, f"the top level is {type(doc).__name__}, not an object of piece: count"
    for key, value in doc.items():
        if value is None:
            continue  # a piece with no package database: recorded, not counted
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None, (f"{key!r} is {value!r}, which is not a count -- every comparison "
                          f"against it would be false, and the run would report nothing worse")
    return doc, None


def write_baseline(args, rows, uncountable, counted, every_piece, unscannable):
    """Decide whether this run may replace the baseline, and replace it. Caller holds the lock."""
    if unscannable:
        print("\nrefusing to write a baseline from a run that could not scan every image",
              file=sys.stderr)
        return 2
    if not rows:
        # Separate from the coverage check below, which counts a no-package-database image as
        # looked at -- correctly, or a full run could never write one. When EVERY image lands
        # there, coverage is satisfied and the file written holds no counts at all. That is
        # not a baseline that passes everything -- an allowance of 0 makes the next run red --
        # it is one that has silently lost the missing-piece check, which is the half nothing
        # else performs. Found by the test beside this, against the first version of this
        # guard.
        print("\nrefusing to write a baseline: this run produced no counts at all",
              file=sys.stderr)
        return 2
    # A piece this run produced neither a count nor a no-package-database line for is a piece
    # nobody looked at, and the file being written REPLACES the committed one -- so every piece
    # left out loses its allowance in silence while the run still exits 0. Measured before this
    # guard existed: `--only busybox --write-baseline` wrote `{}` over a twelve-piece baseline
    # and exited 0. `unscannable` cannot catch it, because an image --only filtered out was
    # never attempted and so never failed. A filter that happens to cover every piece is
    # accepted: the guard is about coverage, not about the flag.
    uncovered = sorted(every_piece - counted - uncountable)
    if uncovered:
        print(f"\nrefusing to write a baseline: this run produced nothing for "
              f"{len(uncovered)} of the {len(every_piece)} piece(s) {args.release} pins: "
              f"{', '.join(uncovered)}", file=sys.stderr)
        print("the baseline replaces the file, so a piece left out of it silently loses its "
              "allowance.", file=sys.stderr)
        return 2
    # null, not absent, for a piece with no package database. Counting it as covered and then
    # leaving it out of the file is how an image the scanner CANNOT UNDERSTAND disappears from
    # the baseline during an otherwise complete write -- coverage is satisfied, the key is
    # gone, and nothing afterwards says the piece exists. Recorded as null it is visible, and
    # a piece that HAD a count and can no longer be scanned is refused below rather than
    # quietly becoming null.
    proposed = {p: None for p in uncountable}
    proposed.update({r["piece"]: r["fixable"] for r in rows})

    if args.baseline.exists():
        # The coverage check asks whether this run looked at everything the RELEASE pins. This
        # asks the other half: whether the file about to be replaced holds something the new
        # one would not. Different questions -- a smaller release.yaml satisfies coverage and
        # still drops pieces -- and the missing-piece check cannot see it either, because that
        # check reads this same file.
        existing, why = read_baseline(args.baseline)
        if existing is None:
            print(f"\nrefusing to write: the baseline already at {args.baseline} cannot be "
                  f"trusted, so what this would replace is unknown -- {why}", file=sys.stderr)
            return 2
        dropped = sorted(set(existing) - set(proposed))
        if dropped:
            print(f"\nrefusing to write a baseline that drops {len(dropped)} piece(s) the "
                  f"current one holds: {', '.join(dropped)}", file=sys.stderr)
            print("a piece dropped from the baseline is no longer held by anything, and the "
                  "missing-piece check reads this same file, so nothing would say so.",
                  file=sys.stderr)
            return 2
        blinded = sorted(k for k, v in existing.items()
                         if isinstance(v, int) and proposed.get(k, 0) is None)
        if blinded:
            print(f"\nrefusing to write: {len(blinded)} piece(s) had a count and this run "
                  f"could not scan them at all: {', '.join(blinded)}", file=sys.stderr)
            print("that is a loss of coverage, not a new baseline. Find out why the scanner "
                  "stopped recognising the image before recording it as unscannable.",
                  file=sys.stderr)
            return 2
        # A baseline is a ratchet. Writing a LOOSER one is how it stops being one, and the
        # documentation already said this flag is for a bump that lowers a count -- nothing
        # enforced it, so an allowance of 1 became 100 and the next ordinary run passed.
        looser = sorted((k, existing[k], proposed[k]) for k in proposed
                        if isinstance(existing.get(k), int)
                        and isinstance(proposed[k], int)
                        and proposed[k] > existing[k])
        if looser and not args.allow_worse:
            print(f"\nrefusing to raise the allowance for {len(looser)} piece(s):",
                  file=sys.stderr)
            for name, was, now in looser:
                print(f"  {name}: {was} fixable at baseline, {now} now", file=sys.stderr)
            print("pass --allow-worse to accept these deliberately. A baseline that follows "
                  "the numbers upward is a record, not a ratchet.", file=sys.stderr)
            return 2

    # Written through a temporary file in the same directory and renamed over the target:
    # write_text truncates first, so an interrupted or out-of-disk write leaves no baseline at
    # all where there used to be a valid one.
    args.baseline.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(proposed, indent=2, sort_keys=True) + "\n"
    # mkstemp rather than a fixed `.tmp` name: it opens with O_CREAT|O_EXCL, so it cannot
    # follow a symlink or an existing file planted at a predictable path, and two runs of this
    # script in one checkout cannot land on the same temporary and clobber each other.
    tmp = None
    try:
        fd, name = tempfile.mkstemp(dir=args.baseline.parent,
                                    prefix=args.baseline.name + ".", suffix=".tmp")
        tmp = pathlib.Path(name)
        with os.fdopen(fd, "w") as fh:
            fh.write(body)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, args.baseline)
    except OSError as e:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        print(f"\ncould not write {args.baseline}: {e}", file=sys.stderr)
        print("the existing baseline is untouched.", file=sys.stderr)
        return 2
    print(f"\nbaseline written to {args.baseline}")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--release", default="release.yaml", type=pathlib.Path)
    ap.add_argument("--baseline", type=pathlib.Path,
                    help="JSON of per-piece fixable counts. The run fails if any piece is WORSE "
                         "than its baseline, and when a piece it names was not scanned. Absent, "
                         "every count is reported and no COUNT fails the run -- an image that "
                         "could not be scanned still does.")
    ap.add_argument("--write-baseline", action="store_true",
                    help="Write this run's fixable counts to --baseline and exit.")
    ap.add_argument("--allow-worse", action="store_true",
                    help="With --write-baseline, accept a count that is HIGHER than the current "
                         "allowance. Without it the write is refused and the pieces are named.")
    ap.add_argument("--only", action="append", default=[],
                    help="Scan only images whose name contains this. Repeatable.")
    args = ap.parse_args()

    if not args.release.exists():
        print(f"no release file at {args.release} -- run this from the repository root", file=sys.stderr)
        return 2
    ok, _, _ = run(["docker", "version"], timeout=60)
    if not ok:
        print("no reachable Docker daemon: nothing was scanned", file=sys.stderr)
        return 2

    by_image = images_from_release(args.release)
    # Held before --only narrows it. A baseline REPLACES the file, so whether a run is complete
    # enough to write one is a question about what the release pins, never about what this run
    # chose to look at.
    # The baseline is keyed by the LAST path segment, so two pieces under different parents --
    # `pieces.api` and `other.api` -- would collapse into one key: a filtered write would satisfy
    # coverage for both, and an unfiltered one would keep whichever was processed last. It does not
    # arise in today's release.yaml, which is exactly why nothing would notice when it started to.
    leaves = {}
    for wheres in by_image.values():
        for where in wheres:
            leaves.setdefault(where.split(".")[-1], set()).add(where)
    ambiguous = sorted(k for k, v in leaves.items() if len(v) > 1)
    if ambiguous:
        print(f"\nrefusing to run: {len(ambiguous)} piece name(s) in {args.release} are not unique "
              f"in their last segment, which is what the baseline is keyed by: "
              f"{', '.join(ambiguous)}", file=sys.stderr)
        print("two pieces sharing a baseline key cannot both be held by it.", file=sys.stderr)
        return 2
    every_piece = set(leaves)
    if args.only:
        by_image = {i: w for i, w in by_image.items() if any(o in i for o in args.only)}
    if not by_image:
        print("release.yaml pinned no images matching the filter: nothing was scanned", file=sys.stderr)
        return 2

    cache_error = prepare_cache()
    if cache_error:
        print(f"refusing to run: {cache_error}", file=sys.stderr)
        print("the advisory database decides every verdict here, so it is not read from a path "
              "this account does not solely control.", file=sys.stderr)
        return 2
    print(f"scanner: {TRIVY}")
    # The real mode, read back. `mkdir(mode=0o700)` does not touch a directory that already
    # exists, and prepare_cache only refuses group- or world-WRITABLE, so a pre-existing 0755
    # passes -- and printing a flat "0700" there states something untrue of the directory.
    print(f"cache:   {CACHE} "
          f"(mode {stat.S_IMODE(pathlib.Path(CACHE).lstat().st_mode):04o}, owned by this user)")
    print(f"advisory database: {db_age()}")
    if not db_usable_offline():
        print(f"  the local database is absent, unreadable or over {MAX_DB_AGE_HOURS}h old, so the")
        print("  scanner is allowed network access this run to refresh it.")
    print(f"scanning {len(by_image)} image(s) pinned by {args.release}\n")

    rows, unscannable, no_db = [], [], []
    for image in sorted(by_image):
        short = image.split("/")[-1].split("@")[0].split(":")[0]
        if "@sha256:" in image:
            # release.yaml can pin two different digests of one image name (engines-minimal is
            # pinned twice, by engines-minimal and by box-ingestion). Without the digest those
            # print as two identical rows and a reader cannot tell which is which.
            short = f"{short}@{image.split('@sha256:')[1][:7]}"
        findings, error = scan_one(image)
        if findings == "NO_PACKAGE_DB":
            no_db.append((short, image))
            print(f"  {short:<22} no package database -- a package scanner cannot answer about it")
            continue
        if findings is None:
            unscannable.append((short, image, error))
            print(f"  {short:<22} COULD NOT SCAN -- {error}")
            continue
        crit = sum(1 for f in findings.values() if f["severity"] == "CRITICAL")
        fixable = sum(1 for f in findings.values() if f["fixed_version"])
        for piece in by_image[image]:
            rows.append({"piece": piece.split(".")[-1], "name": short, "image": image,
                         "total": len(findings), "critical": crit, "fixable": fixable})
        print(f"  {short:<22} {len(findings):>3} found  {crit:>2} critical  {fixable:>3} fixable now")

    print()
    print(f"  {'piece':<18} {'found':>5} {'crit':>5} {'FIXABLE':>8}  image")
    print("  " + "-" * 78)
    for r in sorted(rows, key=lambda r: (-r["fixable"], -r["critical"], r["piece"])):
        print(f"  {r['piece']:<18} {r['total']:>5} {r['critical']:>5} {r['fixable']:>8}  {r['name']}")
    print("  " + "-" * 78)
    # Sum over distinct IMAGES, not over rows: one image pinned by two pieces is one image's worth
    # of findings, and counting it twice would overstate the total by however many pieces share it.
    distinct = {r["image"]: r for r in rows}.values()
    print(f"  {'TOTAL (distinct)':<18} {sum(r['total'] for r in distinct):>5} "
          f"{sum(r['critical'] for r in distinct):>5} {sum(r['fixable'] for r in distinct):>8}"
          f"  across {len(distinct)} image(s)")
    print("\n  'fixable now' is an advisory with a published fix, for at least one affected")
    print("  package, that the image does not carry. A high count is the signature of a base that")
    print("  has stopped receiving updates, or of an image nobody has rebuilt. It counts")
    print("  advisories, not packages: a rebuild removes the exposure, not always the advisory.")

    if no_db:
        print(f"\n  {len(no_db)} image(s) carry no package database, so this tool cannot speak")
        print("  about them at all. A fault in the binary itself would not appear above:")
        for short, image in no_db:
            print(f"    {short}")

    if unscannable:
        print(f"\n  {len(unscannable)} image(s) could not be scanned. The totals above are NOT a")
        print("  statement about them, and this run is not a clean result:")
        for short, image, error in unscannable:
            print(f"    {short}: {error}")

    uncountable = {w.split(".")[-1] for _, image in no_db for w in by_image[image]}
    counted = {r["piece"] for r in rows}

    if args.write_baseline:
        if not args.baseline:
            print("\n--write-baseline needs --baseline <path>", file=sys.stderr)
            return 2
        args.baseline.parent.mkdir(parents=True, exist_ok=True)
        # Reading the current baseline, validating it and replacing it are three operations, so
        # two concurrent writes both read the same allowance and the later `os.replace` wins --
        # which can RAISE the allowance of the file it actually replaced, with neither run passing
        # --allow-worse and both exiting 0. A unique temporary stops them clobbering each other's
        # temporary; it does not make the ratchet atomic. Refusing rather than waiting: a second
        # scan of the same twelve images is minutes of work nobody wants silently queued, and it
        # would also be fighting this one for the advisory-database cache.
        lock = args.baseline.with_name(args.baseline.name + ".lock")
        with open(lock, "a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                print(f"\nrefusing to write: another run holds {lock}", file=sys.stderr)
                print("two writes racing can raise an allowance without --allow-worse. Wait for "
                      "it to finish.", file=sys.stderr)
                return 2
            return write_baseline(args, rows, uncountable, counted, every_piece, unscannable)

    if not rows:
        # No counts at all, from any image. The write path already refused this; the comparison
        # and bare-reporting paths did not, so a run where EVERY image came back with no package
        # database -- the signature of a broken scanner or a wrong argument -- exited 0. Measured:
        # EXIT=0 with no baseline and two no-package-database images.
        print("\nrefusing to call this a result: no image produced a count", file=sys.stderr)
        return 2

    if not args.baseline:
        # No baseline to compare against. A count fails nothing; an image nobody could scan still
        # does, which is why this is not simply `return 0`.
        return 2 if unscannable else 0

    if not args.baseline.exists():
        print(f"\nno baseline at {args.baseline}: write one with --write-baseline", file=sys.stderr)
        return 2
    base, why = read_baseline(args.baseline)
    if base is None:
        print(f"\nthe baseline at {args.baseline} cannot be trusted -- {why}", file=sys.stderr)
        print("every verdict below would be measured against it, so this run makes no claim.",
              file=sys.stderr)
        return 2

    # Every diagnostic is printed and THEN the exit status is chosen. Returning at the first
    # problem meant a run with an unscannable image, or a baseline naming a piece nobody scanned,
    # reported only that -- and never the regression it had already computed.
    worse = [(r["piece"], base[r["piece"]], r["fixable"]) for r in rows
             if isinstance(base.get(r["piece"]), int) and r["fixable"] > base[r["piece"]]]
    # Over everything this run LOOKED AT, countable or not. Computed from the rows alone, a piece
    # that is both unscannable and absent from the baseline is held by nothing and says nothing.
    unheld = sorted((counted | uncountable) - set(base))
    # An image in the baseline that this run produced nothing for is not "unchanged": it is an
    # image nobody looked at, and the baseline is the only place saying it should exist.
    missing = sorted(set(base) - counted - uncountable)
    # And the half the baseline cannot see: a piece the RELEASE pins that this run never reached.
    # `every_piece` was already computed before --only was applied and the write path already used
    # it; the comparison path did not, so `--only oaf-api` against a release pinning api and ui,
    # with a baseline holding only api, exited 0 and printed that nothing was worse -- while ui was
    # never scanned. That is the fault this whole change is about, one path along.
    unlooked = sorted(every_piece - counted - uncountable)
    # The mirror: the baseline says the scanner cannot speak about this piece, and this run
    # counted it. Good news, and still a baseline that no longer describes the release.
    recovered = sorted(r["piece"] for r in rows if base.get(r["piece"], 0) is None)
    # The write path refuses to turn a count into null. Nothing refused it HERE, so a piece with
    # an allowance of 3 that the scanner can no longer parse at all passed as "not worse" and the
    # run printed that nothing was wrong -- the same hole this commit closes on the write side,
    # left open on the read side. Only a piece recorded as null may be uncountable.
    blinded = sorted(p for p in uncountable if isinstance(base.get(p), int))

    if worse:
        print("\nWORSE THAN BASELINE:", file=sys.stderr)
        for name, was, now in worse:
            print(f"  {name}: {was} fixable at baseline, {now} now", file=sys.stderr)
    if unheld:
        print(f"\n{len(unheld)} piece(s) are not in the baseline at all, so nothing holds them: "
              f"{', '.join(unheld)}", file=sys.stderr)
    if missing:
        print(f"\nthe baseline names {len(missing)} image(s) this run never scanned: "
              f"{', '.join(missing)}", file=sys.stderr)
    if unlooked:
        print(f"\n{args.release} pins {len(unlooked)} piece(s) this run produced nothing for: "
              f"{', '.join(unlooked)}", file=sys.stderr)
        print("a verdict from a run that did not look at everything is not a verdict about the "
              "release.", file=sys.stderr)
    if recovered:
        print(f"\nthe baseline records {len(recovered)} piece(s) as unscannable that this run "
              f"counted: {', '.join(recovered)}. Refresh it with --write-baseline.",
              file=sys.stderr)
    if blinded:
        print(f"\n{len(blinded)} piece(s) have a counted allowance and this run could not scan "
              f"them at all: {', '.join(blinded)}", file=sys.stderr)
        print("their allowances are not being held by anything. Find out why the scanner stopped "
              "recognising the image.", file=sys.stderr)

    if unscannable or missing or unheld or recovered or blinded or unlooked:
        return 2
    if worse:
        return 1
    print("\nno image is worse than its baseline")
    return 0


if __name__ == "__main__":
    sys.exit(main())
