#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians
#
# Tests for scripts/backup_to_spaces.sh. Run from anywhere:
#
#     sh tests/test_backup_to_spaces.sh
#
# WHAT THIS COVERS, AND WHAT IT DOES NOT. Every case here is a REFUSAL, and each one asserts the
# refusal names which check failed AND that the other two refusal codes are absent. That pairing is
# the point: a script that refused everything with one generic "backup failed" would satisfy a test
# that only looked for a non-zero exit, and an operator reading a timer's log could not tell a
# missing bucket from a stale directory.
#
# The happy path is NOT tested here and cannot be: it needs a live install, an open maintenance
# session and a real bucket. A stubbed oaf-admin that wrote plausible files would test the stub.
# What stands in for it is the last case below -- a negative control that satisfies all three
# preconditions and asserts the script gets PAST them, so the three refusals above are known to
# fire for their own reason rather than because the script refuses unconditionally. The upload and
# the delete-after-confirm are exercised for the first time against the real install.

set -u

ROOT=$(cd "$(dirname "$0")/.." && pwd)
SCRIPT="$ROOT/scripts/backup_to_spaces.sh"

BUCKET_CODE='backup.bucket_not_configured'
EXISTS_CODE='backup.output_directory_exists'
TOOL_CODE='backup.upload_tool_missing'
FILES_CODE='backup.files_dir_not_set'
FILES_BAD_CODE='backup.files_dir_not_usable'

passed=0
failed=0

fail() {
    failed=$((failed + 1))
    printf 'FAIL %s: %s\n' "$case_name" "$1"
    [ -n "${out:-}" ] && printf '     output was: %s\n' "$out"
}

ok() {
    passed=$((passed + 1))
    printf 'ok   %s\n' "$case_name"
}

# Asserts the run refused with exactly one of the three named codes: $1 present, the other two
# absent. The absence half is what makes the three distinguishable.
expect_only() {
    want=$1
    if [ "$status" -eq 0 ]; then
        fail "expected a non-zero exit, got 0"
        return
    fi
    case $out in
        *"$want"*) ;;
        *) fail "expected the refusal to name $want"; return ;;
    esac
    for other in "$BUCKET_CODE" "$EXISTS_CODE" "$TOOL_CODE"; do
        [ "$other" = "$want" ] && continue
        case $out in
            *"$other"*) fail "the refusal also named $other, so the reason is ambiguous"; return ;;
        esac
    done
    ok
}

# A directory of stub tools, so a case about one precondition is not failed by another.
make_stubs() {
    mkdir -p "$1"
    printf '#!/bin/sh\nexit 0\n' > "$1/aws"
    # Stands in for a backup that FAILS part-way: it makes the --out directory, writes one partial
    # file into it, and exits non-zero. It never stands in for a successful backup -- a stub that
    # wrote a plausible whole set would be testing the stub.
    cat > "$1/oaf-admin" <<'STUB'
#!/bin/sh
out=''
while [ $# -gt 0 ]; do
    case $1 in --out) out=$2; shift 2 ;; *) shift ;; esac
done
[ -n "$out" ] && { mkdir -p "$out"; printf 'partial\n' > "$out/postgres.dump"; }
echo "stub oaf-admin: stopping part-way, as a failed backup does" >&2
exit 9
STUB
    # Stands in for a backup that exits zero having written an INCOMPLETE set: manifest.json is
    # written last by the real command, so a set without it is one that stopped before the end.
    cat > "$1/oaf-admin-incomplete" <<'STUB'
#!/bin/sh
out=''
while [ $# -gt 0 ]; do
    case $1 in --out) out=$2; shift 2 ;; *) shift ;; esac
done
mkdir -p "$out"
printf 'rows\n' > "$out/postgres.dump"
exit 0
STUB
    chmod +x "$1/aws" "$1/oaf-admin" "$1/oaf-admin-incomplete"
}

run_script() {
    out=$(env -i PATH="$stub_path" HOME="$tmp" \
        OAF_BACKUP_LOCAL_DIR="$tmp/backups" \
        OAF_BACKUP_STAMP=run-under-test \
        OAF_FILES_DIR="$tmp/files" \
        "$@" sh "$SCRIPT" 2>&1)
    status=$?
}

tmp=$(mktemp -d) || { echo "cannot make a temporary directory"; exit 1; }
trap 'rm -rf "$tmp"' EXIT INT TERM
stubs="$tmp/bin"
mkdir -p "$tmp/files"
make_stubs "$stubs"
stub_path="$stubs:/usr/bin:/bin"

# ---------------------------------------------------------------- the script exists and parses

case_name='the script exists'
if [ -f "$SCRIPT" ]; then ok; else fail "no $SCRIPT"; fi

case_name='the script is valid POSIX shell'
if out=$(sh -n "$SCRIPT" 2>&1); then ok; else fail "sh -n rejected it"; fi
out=''

if [ ! -f "$SCRIPT" ]; then
    printf '\n%s passed, %s failed\n' "$passed" "$((failed + 1))"
    printf 'the script does not exist, so no behaviour was tested\n'
    exit 1
fi

# ---------------------------------------------------------------- 1. the bucket is not configured

case_name='an unset bucket is refused by name'
rm -rf "$tmp/backups"
run_script OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
expect_only "$BUCKET_CODE"

case_name='an empty bucket is refused by name'
rm -rf "$tmp/backups"
run_script OAF_BACKUP_SPACES_BUCKET='' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
expect_only "$BUCKET_CODE"

case_name='an unset bucket writes nothing'
if [ -e "$tmp/backups/run-under-test" ]; then
    fail "the output directory was created before the refusal"
else
    ok
fi

# ---------------------------------------------------------------- 2. the upload tool is missing

case_name='an upload tool absent from PATH is refused by name'
rm -rf "$tmp/backups"
empty="$tmp/empty-bin"
mkdir -p "$empty"
cp "$stubs/oaf-admin" "$empty/oaf-admin"
saved_path=$stub_path
stub_path="$empty:/usr/bin:/bin"
run_script OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
expect_only "$TOOL_CODE"
stub_path=$saved_path

case_name='a missing upload tool writes nothing'
if [ -e "$tmp/backups/run-under-test" ]; then
    fail "the output directory was created before the refusal"
else
    ok
fi

case_name='the refusal names the variable that chooses the upload tool'
case $out in
    *OAF_BACKUP_UPLOAD_CMD*) ok ;;
    *) fail 'the operator is not told which variable selects the tool' ;;
esac

# ---------------------------------------------------------- 3. the output directory already exists

case_name='an existing output directory is refused by name'
rm -rf "$tmp/backups"
mkdir -p "$tmp/backups/run-under-test"
run_script OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
expect_only "$EXISTS_CODE"

case_name='an EMPTY existing output directory is refused too'
# oaf-admin backup refuses a directory that exists even when it is empty
# (docs/operations/backup-restore.md), so the script must not try to be helpful here.
rm -rf "$tmp/backups"
mkdir -p "$tmp/backups/run-under-test"
run_script OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
expect_only "$EXISTS_CODE"

case_name='an existing output directory is left untouched'
rm -rf "$tmp/backups"
mkdir -p "$tmp/backups/run-under-test"
printf 'operator data\n' > "$tmp/backups/run-under-test/keep-me"
run_script OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
if [ -f "$tmp/backups/run-under-test/keep-me" ]; then ok; else fail 'the refusal deleted it'; fi
rm -rf "$tmp/backups"

# ------------------------------------------------- the maintenance credential, refused before work

case_name='a missing maintenance URL is refused before any directory is made'
rm -rf "$tmp/backups"
run_script OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test'
if [ "$status" -eq 0 ]; then
    fail 'expected a non-zero exit'
elif [ -e "$tmp/backups/run-under-test" ]; then
    fail 'the output directory was created before the refusal'
else
    case $out in
        *backup.maint_url_not_set*) ok ;;
        *) fail 'the refusal does not name the missing maintenance URL' ;;
    esac
fi

# -------------------------------------- the staging root's mode, refused and NOT chmod-ed away

# postgres.dump lands in the staging root unencrypted, so a group-writable or world-readable root
# is a disclosure before the upload ever happens, and the bucket policy does not cover it. A login
# umask of 0002 is ordinary -- it is this host's -- and a plain mkdir under it gives 0755 or 0775.

case_name='a staging root with group and other bits is refused by name'
rm -rf "$tmp/backups"
mkdir -p "$tmp/backups"
chmod 0755 "$tmp/backups"
run_script OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
if [ "$status" -eq 0 ]; then
    fail 'a world-readable staging root was accepted'
else
    case $out in
        *backup.staging_dir_too_permissive*) ok ;;
        *) fail 'the refusal does not name the staging directory mode' ;;
    esac
fi

case_name='the refusal prints the mode it found'
case $out in
    *755*) ok ;;
    *) fail 'the operator is not told what the mode was' ;;
esac

case_name='the too-permissive staging root is left as it was, not quietly tightened'
# Narrowing it silently hides whose directory it was, and hides that an earlier run was exposed.
left=$(stat -c '%a' "$tmp/backups" 2>/dev/null || stat -f '%Lp' "$tmp/backups" 2>/dev/null)
if [ "$left" = "755" ] || [ "$left" = "0755" ]; then
    ok
else
    fail "the script changed the mode to $left instead of refusing"
fi

case_name='a group-writable staging root is refused too'
rm -rf "$tmp/backups"
mkdir -p "$tmp/backups"
chmod 0770 "$tmp/backups"
run_script OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
case $out in
    *backup.staging_dir_too_permissive*) ok ;;
    *) fail 'only the other-readable case is caught, not the group-writable one' ;;
esac

# The control. Without it, a mode check that refused every directory -- or one hard-wired to
# refuse -- would pass the four cases above and nothing would notice.
case_name='an owner-only staging root gets PAST the mode check'
rm -rf "$tmp/backups"
mkdir -p "$tmp/backups"
chmod 0700 "$tmp/backups"
run_script OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
case $out in
    *backup.staging_dir_too_permissive*|*backup.staging_dir_mode_unknown*)
        fail 'a 0700 staging root was still refused on its mode' ;;
    *backup.command_failed*)
        # It got as far as the stub backup, which is the point: the refusal above is about the
        # mode and not about the directory existing.
        ok ;;
    *) fail "expected to reach the backup command; got: $out" ;;
esac

case_name='a staging root the script creates itself is owner-only'
rm -rf "$tmp/backups"
run_script OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
made=$(stat -c '%a' "$tmp/backups" 2>/dev/null || stat -f '%Lp' "$tmp/backups" 2>/dev/null)
if [ "$made" = "700" ] || [ "$made" = "0700" ]; then
    ok
else
    fail "the script created the staging root as $made under a 0002 umask"
fi

case_name='the directory oaf-admin writes under --out is owner-only too'
# The umask, not the mkdir: the modes of whatever the backup command writes are not ours to pick,
# so they have to be constrained before it runs. The stub creates --out the same way it would.
if [ -d "$tmp/backups/run-under-test" ]; then
    inner=$(stat -c '%a' "$tmp/backups/run-under-test" 2>/dev/null \
        || stat -f '%Lp' "$tmp/backups/run-under-test" 2>/dev/null)
    if [ "$inner" = "700" ] || [ "$inner" = "0700" ]; then
        ok
    else
        fail "the backup command's own directory is $inner, so the umask is not constraining it"
    fi
else
    fail 'the stub did not create the output directory, so nothing was checked'
fi
rm -rf "$tmp/backups"

# ----------------------------------------- negative control: all three preconditions satisfied

# Without this, the three cases above would pass against a script whose first line was `exit 1`.
case_name='with all three preconditions met the script gets past them'
rm -rf "$tmp/backups"
run_script OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
if [ "$status" -eq 0 ]; then
    fail 'the stub oaf-admin fails, so a zero exit means the failure was not noticed'
else
    hit=''
    for code in "$BUCKET_CODE" "$EXISTS_CODE" "$TOOL_CODE"; do
        case $out in *"$code"*) hit=$code ;; esac
    done
    if [ -n "$hit" ]; then
        fail "still refused with $hit, so the matching case above proves nothing"
    else
        case $out in
            *backup.command_failed*) ok ;;
            *) fail 'the failed backup command is not named in the refusal' ;;
        esac
    fi
fi

case_name='a failed backup command leaves its partial directory for the operator'
# Nothing is deleted on a failure: a half-written set on disk is evidence, and the script must
# never be the reason a backup disappears. The stub writes postgres.dump before failing, so this
# asserts the file survives rather than merely that a directory exists.
if [ -f "$tmp/backups/run-under-test/postgres.dump" ]; then
    ok
else
    fail 'the partial output was removed'
fi

# --------------------------------------- an incomplete set is not uploaded as if it were whole

case_name='a set with no manifest.json is refused and not uploaded'
rm -rf "$tmp/backups"
run_script OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_BACKUP_ADMIN_CMD='oaf-admin-incomplete' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
if [ "$status" -eq 0 ]; then
    fail 'an incomplete set was accepted'
else
    case $out in
        *backup.set_incomplete*) ok ;;
        *) fail 'the refusal does not name the incomplete set' ;;
    esac
fi

case_name='an incomplete set is kept on the host'
if [ -f "$tmp/backups/run-under-test/postgres.dump" ]; then ok; else fail 'it was deleted'; fi
rm -rf "$tmp/backups"

# ---------------------------------------------------------------- the three codes are distinct

case_name='the four refusal codes are four different strings'
if [ "$BUCKET_CODE" != "$EXISTS_CODE" ] \
   && [ "$BUCKET_CODE" != "$TOOL_CODE" ] \
   && [ "$BUCKET_CODE" != "$FILES_CODE" ] \
   && [ "$EXISTS_CODE" != "$TOOL_CODE" ] \
   && [ "$EXISTS_CODE" != "$FILES_CODE" ] \
   && [ "$TOOL_CODE" != "$FILES_CODE" ]; then
    ok
else
    fail 'two of the codes are the same string'
fi

# ------------------------------------------------- the object store is not open to this run
#
# Without it `oaf-admin backup` reports every object the snapshot references as missing from
# the store, which reads as a fault in the data rather than in the environment.

case_name='an unset object-store directory is refused by name'
rm -rf "$tmp/backups"
run_script OAF_FILES_DIR='' \
    OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
expect_only "$FILES_CODE"

case_name='the refusal says where to open one'
if printf '%s' "$out" | grep -q 'backup-restore.md'; then
    ok
else
    fail "the refusal does not point at the procedure: $out"
fi

case_name='a real object-store directory reaches the backup command'
rm -rf "$tmp/backups"
run_script OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
if printf '%s' "$out" | grep -q 'taking a backup into'; then
    ok
else
    fail "did not reach the backup command: $out"
fi

case_name='an object-store directory that does not exist is refused by name'
rm -rf "$tmp/backups"
run_script OAF_FILES_DIR="$tmp/no-such-store" \
    OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
expect_only "$FILES_BAD_CODE"

case_name='the refusal for a deleted store says a session must be open'
if printf '%s' "$out" | grep -q 'open one first'; then
    ok
else
    fail "the refusal does not say to open a session: $out"
fi

case_name='a symlinked object store is refused, because the store refuses one'
rm -rf "$tmp/backups"
ln -sfn "$tmp/files" "$tmp/files-link"
run_script OAF_FILES_DIR="$tmp/files-link" \
    OAF_BACKUP_SPACES_BUCKET='s3://oaf-backups-test' \
    OAF_MAINT_URL='postgresql://oaf_maint:pw@127.0.0.1:55432/oaf'
expect_only "$FILES_BAD_CODE"

case_name='the unset and the unusable store are different codes'
if [ "$FILES_CODE" != "$FILES_BAD_CODE" ]; then ok; else fail 'the two codes are the same string'; fi

case_name='the script never deletes the local copy before confirming the upload'
# A text assertion, because the ordering cannot be run here: the delete must come after the
# listing that confirms the objects arrived.
# The CALL SITE, not the name: `upload_not_confirmed` also appears in this script's own list of
# refusal codes near the top, and matching that comment would put the confirmation above the delete
# no matter where either one actually is.
confirm_line=$(grep -n 'refuse backup.upload_not_confirmed' "$SCRIPT" | tail -1 | cut -d: -f1)
delete_line=$(grep -n '^[[:space:]]*rm -rf "\$OUT"[[:space:]]*$' "$SCRIPT" | tail -1 | cut -d: -f1)
if [ -n "$confirm_line" ] && [ -n "$delete_line" ] && [ "$confirm_line" -lt "$delete_line" ]; then
    ok
else
    fail 'the local copy is not deleted after a confirmation step'
fi

printf '\n%s passed, %s failed\n' "$passed" "$failed"
[ "$failed" -eq 0 ] || exit 1
