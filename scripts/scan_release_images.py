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
# first is not. So the headline is how many findings have a FIXED VERSION PUBLISHED that the image
# does not carry -- that is the count a rebuild or a base bump would actually remove.
#
# Measured on 2026-12-18, which is why the column exists: oaf-ui on an end-of-life Alpine carried 62
# findings and ALL 62 had a published fix it could never receive, while oaf-api on current Debian
# carried 19 of which only 5 did. Same order of magnitude, opposite meaning.
#
# ## It refuses rather than reporting a comfortable zero
#
# Every way this can fail to look -- no daemon, an image it cannot pull, a scanner that exits
# non-zero, output it cannot parse -- is reported as COULD NOT SCAN and makes the whole run exit 2.
# A scan that silently skips an image and prints no findings for it is indistinguishable from a
# clean one, and the clean reading is the one a reader keeps.

import argparse, json, os, stat, subprocess, sys, datetime, pathlib, tempfile

# Pinned by digest, with the version beside it, for the same reason this script exists: an
# unpinned scanner is a third-party image we hand our machine to, and :latest means whatever was
# pushed to that tag most recently. Pinning the image does NOT freeze the advisory data -- the
# database is downloaded at run time into CACHE and is not baked into the image (verified: a fresh
# container with no cache mounted carries no database at all), so the two move independently.
# Bump deliberately: read the release notes, then `docker pull`, then update both halves.
TRIVY_VERSION = "0.77.0"
TRIVY = "aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36"
# Per-user and private, never /tmp. The advisory database decides every verdict this script
# prints, so a path another account can write is a path another account can plant a database in --
# and an empty database reports every image as clean, which is the most comfortable wrong answer
# available. It is created 0700 and checked before use.
CACHE = str(pathlib.Path(
    os.environ.get("XDG_CACHE_HOME") or (pathlib.Path.home() / ".cache")) / "oaf-trivy")
# A database older than this is not used offline: a stale one under-reports in silence, and
# under-reporting is indistinguishable from good news.
MAX_DB_AGE_HOURS = 48


def run(cmd, timeout=1800):
    """Return (ok, stdout, stderr). Never raises: the caller decides what a failure means."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return False, "", f"timed out after {timeout}s"
    except OSError as e:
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
            "-v", f"{CACHE}:/root/.cache/",
            TRIVY, "image", "--scanners", "vuln",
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
    # Results is absent (not empty) for an image the scanner understood and found nothing in, and
    # also for one whose OS it does not recognise. Those are different, and only the second is a
    # reason to doubt the answer, so say which happened.
    if doc.get("Results") is None and not doc.get("Metadata", {}).get("OS"):
        # Distinct from a failure to look. A static image such as busybox has no package database,
        # so a package scanner has nothing of its kind to read -- permanently, not today. It is
        # reported every run and never counted as clean, but it does not fail the run, because a
        # check that can never pass is a check somebody deletes.
        return "NO_PACKAGE_DB", None
    found = {}
    for result in doc.get("Results") or []:
        for v in result.get("Vulnerabilities") or []:
            fix = v.get("FixedVersion") or ""
            prev = found.get(v["VulnerabilityID"])
            # One advisory is often reported against several packages in one image, and those
            # records do NOT agree about fixability. Measured on caddy:2.10-alpine: 125 records
            # collapse to 93 advisories, 26 advisories appear more than once, and
            # CVE-2026-116587 is reported against go-jose/v3 with no published fix and against
            # go-jose/v4 fixed in 4.1.6. Keyed by id alone with the last write winning, the same
            # image could report a different FIXABLE depending only on the order the scanner
            # emitted its records -- an order-dependent headline number. Keep whichever record
            # carries a fix, so the count is the same whichever order they arrive in.
            if prev is None or (not prev["fixed_version"] and fix):
                found[v["VulnerabilityID"]] = {
                    "severity": v["Severity"],
                    "package": v.get("PkgName"),
                    "fixed_version": fix,
                }
    return found, None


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
    """True only when the local database is ours, parses, and is fresh enough to rely on.

    The existence of a file is not evidence about its contents. This is what decides whether the
    scanner runs with no network, so getting it wrong means scanning against whatever is on disk.
    """
    meta = pathlib.Path(CACHE) / "db" / "metadata.json"
    if not meta.is_file():
        return False
    try:
        stamp = json.loads(meta.read_text()).get("UpdatedAt", "")
        when = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (ValueError, KeyError, json.JSONDecodeError, OSError):
        return False
    age = (datetime.datetime.now(datetime.timezone.utc) - when).total_seconds() / 3600
    return 0 <= age <= MAX_DB_AGE_HOURS


def db_age():
    """How old the advisory database is. A stale database gives a stale answer and says nothing."""
    meta = pathlib.Path(CACHE) / "db" / "metadata.json"
    if not meta.exists():
        return "unknown (no local database yet; this run will download one)"
    try:
        stamp = json.loads(meta.read_text()).get("UpdatedAt", "")
        when = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        hours = (datetime.datetime.now(datetime.timezone.utc) - when).total_seconds() / 3600
        return f"{when:%Y-%m-%d %H:%M UTC} ({hours:.0f}h old)"
    except (ValueError, KeyError, json.JSONDecodeError) as e:
        return f"unreadable ({e})"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--release", default="release.yaml", type=pathlib.Path)
    ap.add_argument("--baseline", type=pathlib.Path,
                    help="JSON of per-piece fixable counts. The run fails if any piece is WORSE "
                         "than its baseline. Absent, every count is reported and nothing fails.")
    ap.add_argument("--write-baseline", action="store_true",
                    help="Write this run's fixable counts to --baseline and exit.")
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
    every_piece = {w.split(".")[-1] for wheres in by_image.values() for w in wheres}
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
    print("\n  'fixable now' is a published fix the image does not carry: a rebuild or a base bump")
    print("  would remove it. A high fixable count is the signature of a base that has stopped")
    print("  receiving updates, or of an image nobody has rebuilt.")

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

    if args.write_baseline:
        if not args.baseline:
            print("\n--write-baseline needs --baseline <path>", file=sys.stderr)
            return 2
        if unscannable:
            print("\nrefusing to write a baseline from a run that could not scan every image",
                  file=sys.stderr)
            return 2
        # A piece this run produced no row for is a piece nobody looked at, and the file being
        # written REPLACES the committed one -- so every piece left out loses its allowance in
        # silence and the ratchet stops holding it, while the run still exits 0. Measured before
        # this guard existed: `--only busybox --write-baseline` wrote `{}` over a twelve-piece
        # baseline and exited 0. `unscannable` cannot catch it, because an image --only filtered
        # out was never attempted and so never failed.
        if not rows:
            # Separate from the coverage check below, which counts a no-package-database image as
            # looked at -- correctly, or a full run could never write one. When EVERY image lands
            # there, coverage is satisfied and the file written is `{}`: a baseline that holds
            # nothing, passes everything, and reads exactly like a tightened one. Found by the
            # test beside this, against the first version of this guard.
            print("\nrefusing to write a baseline: this run produced no counts at all",
                  file=sys.stderr)
            return 2
        covered = {r["piece"] for r in rows}
        for _, image in no_db:
            covered |= {w.split(".")[-1] for w in by_image[image]}
        uncovered = sorted(every_piece - covered)
        if uncovered:
            print(f"\nrefusing to write a baseline: this run produced no row for "
                  f"{len(uncovered)} of the {len(every_piece)} piece(s) {args.release} pins: "
                  f"{', '.join(uncovered)}", file=sys.stderr)
            print("the baseline replaces the file, so a piece left out of it silently loses its "
                  "allowance. Write one from a full run, without --only.", file=sys.stderr)
            return 2
        args.baseline.parent.mkdir(parents=True, exist_ok=True)
        args.baseline.write_text(json.dumps(
            {r["piece"]: r["fixable"] for r in rows}, indent=2, sort_keys=True) + "\n")
        print(f"\nbaseline written to {args.baseline}")
        return 0

    if unscannable:
        return 2

    if args.baseline:
        if not args.baseline.exists():
            print(f"\nno baseline at {args.baseline}: write one with --write-baseline", file=sys.stderr)
            return 2
        base = json.loads(args.baseline.read_text())
        worse = [(r["piece"], base.get(r["piece"]), r["fixable"]) for r in rows
                 if r["fixable"] > base.get(r["piece"], 0)]
        # An image in the baseline that this run did not produce a row for is not "unchanged": it is
        # an image nobody looked at, and the baseline is the only place saying it should exist.
        missing = sorted(set(base) - {r["piece"] for r in rows})
        if missing:
            print(f"\nthe baseline names {len(missing)} image(s) this run never scanned: "
                  f"{', '.join(missing)}", file=sys.stderr)
            return 2
        if worse:
            print("\nWORSE THAN BASELINE:", file=sys.stderr)
            for name, was, now in worse:
                print(f"  {name}: {was} fixable at baseline, {now} now", file=sys.stderr)
            return 1
        print("\nno image is worse than its baseline")
    return 0


if __name__ == "__main__":
    sys.exit(main())
