#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians
#
# Host-side scheduled backup to S3-compatible object storage (DigitalOcean Spaces).
#
#     sh scripts/backup_to_spaces.sh
#
# It takes one backup set with `oaf-admin backup`, uploads it, confirms the objects arrived by
# listing them back, and only then removes the local copy.
#
# ## This runs on the host, as the operator. There is no compose service for it, by design
#
# ADR 0010 point 7a, written up in docs/operations/backup-restore.md: the `oaf_maint` login these
# commands use can read and write every row on the server, so its password stays with the operator
# and outside every service's reach. The platform images therefore ship no `pg_dump`, nothing hands
# that password to a container, and it is never written to the secrets volume; no service logs in as
# `oaf_maint` (docs/operations/services.md). A service that held this password would overturn a
# customer-visible security posture, and the topology gate would refuse it anyway -- only `api` and
# `api-internal` may hold the master-key volume (scripts/check_topology.py, rule 3).
#
# So the scheduler is the host's, not the install's: a systemd timer or a crontab entry owned by the
# operator, reading the password from wherever the operator keeps it. That is the same placement
# "Scheduled backups" in docs/operations/backup-restore.md already asks for.
#
# ## Run it inside an open maintenance session
#
# This script opens no session of its own. Opening one means publishing Postgres on loopback and
# copying the master keys out of their volume, which recreates the Postgres container and is not
# something a timer should own unattended. Export the session's variables first -- see "Open a
# maintenance session" in docs/operations/backup-restore.md -- and `oaf-admin` names any that are
# missing itself (`maintenance.vault_not_configured`).
#
# ## What ends up in the bucket, and why its access policy is load-bearing
#
# A backup set is `manifest.json`, `postgres.dump`, `master-keys/NNN.sealed` (one per master key the
# server still keeps) and the sealed stored files the dump refers to. The `.sealed` files are
# encrypted with the master key backup passphrase and open with nothing else.
#
# `postgres.dump` is NOT encrypted. It is a whole-database `pg_dump` and holds every row on the
# server: every tenant's workflows and runs, every audit record, every settings row. The destination
# bucket is therefore as sensitive as the database itself. It must be private -- no public read, no
# public listing -- with credentials scoped to that one bucket and to writing, and versioning on so
# a wrong sync cannot erase history. A bucket that is merely at an address nobody has guessed is not
# access control.
#
# ## The staging directory on the host is owner-only, and that is not a convenience
#
# The dump sits on the host, unencrypted, from the moment `oaf-admin backup` writes it until the
# upload is confirmed. The bucket policy above does not cover that window. A login umask of 0002 is
# ordinary -- it is this host's -- and a plain `mkdir` under it produces mode 775: group-writable,
# world-readable. On a host with any second login that is a full disclosure of every tenant's data.
#
# So `umask 077` is set below, before anything is created, which also covers whatever modes
# `oaf-admin` would otherwise pick for the files it writes under `--out`; the staging root is created
# `0700`; and a staging root that already exists with any group or other bit set is **refused, not
# quietly tightened**. Do not add a `chmod` here to make a wider directory usable: a pre-existing
# 0777 staging directory is either somebody's mistake or somebody else's directory, and silently
# narrowing it hides which one, and hides that the dump was already exposed on an earlier run.
#
# ## Refusals
#
# Every refusal prints one `backup.<reason>` code and exits non-zero, because a timer's only reader
# is a log. A single "backup failed" could not tell a missing bucket from a stale directory.
#
#   backup.bucket_not_configured   OAF_BACKUP_SPACES_BUCKET is unset or empty
#   backup.upload_tool_missing     the upload client is not on PATH
#   backup.maint_url_not_set       no OAF_MAINT_URL, so `backup --no-prompt` cannot authenticate
#   backup.files_dir_not_set       no OAF_FILES_DIR, so the object store is not open to this run
#   backup.files_dir_not_usable    OAF_FILES_DIR is a symlink, or not an existing directory
#   backup.staging_dir_too_permissive  the staging root exists with a group or other bit set
#   backup.staging_dir_mode_unknown    its mode could not be read, so it could not be checked
#   backup.output_directory_exists this run's directory is already there
#   backup.command_failed          `oaf-admin backup` exited non-zero
#   backup.set_incomplete          the set is missing manifest.json or postgres.dump
#   backup.upload_failed           the sync command exited non-zero
#   backup.listing_failed          the confirming listing could not be read
#   backup.upload_not_confirmed    an object in the local set is not in the remote listing
#
# Nothing local is removed except after a confirmed upload, so every one of these leaves whatever
# was written on the host for the operator to look at.
#
# ## Environment
#
#   OAF_BACKUP_SPACES_BUCKET    required. `s3://bucket`, `s3://bucket/prefix`, or a bare name.
#   OAF_BACKUP_SPACES_ENDPOINT  default https://sfo3.digitaloceanspaces.com
#   OAF_BACKUP_LOCAL_DIR        default /srv/oaf-backups. Staging root; one new directory per run.
#   OAF_BACKUP_STAMP            default the run's UTC start time. Names the directory and the
#                               object prefix, so a set is found in the bucket by when it was taken.
#   OAF_BACKUP_UPLOAD_CMD       default `aws`. An AWS-CLI-compatible client: `s3 sync`, `s3 ls`.
#   OAF_BACKUP_ADMIN_CMD        default `oaf-admin`.
#   OAF_MAINT_URL               required: the `oaf_maint` login, in this one command's environment.
#   OAF_FILES_DIR               required: the maintenance session's copy of the object store. Without
#                               it `backup` reads a store that is not there and reports every object
#                               the snapshot references as missing.
#   AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_DEFAULT_REGION
#                               the Spaces key, read by the upload client.
#   plus the maintenance session's own variables (OAF_DATABASE_HOST, OAF_MASTER_KEY_DIR, ...).

set -eu

# Before anything is created: every directory and file this script or `oaf-admin backup` writes is
# owner-only. postgres.dump is unencrypted and holds every row, and this host's login umask is 0002.
umask 077

refuse() {
    code=$1
    shift
    printf 'backup refused: %s: %s\n' "$code" "$*" >&2
    exit 1
}

note() {
    printf '%s\n' "$*"
}

ADMIN=${OAF_BACKUP_ADMIN_CMD:-oaf-admin}
UPLOAD=${OAF_BACKUP_UPLOAD_CMD:-aws}
LOCAL_ROOT=${OAF_BACKUP_LOCAL_DIR:-/srv/oaf-backups}
ENDPOINT=${OAF_BACKUP_SPACES_ENDPOINT:-https://sfo3.digitaloceanspaces.com}
BUCKET=${OAF_BACKUP_SPACES_BUCKET:-}
STAMP=${OAF_BACKUP_STAMP:-$(date -u +%Y-%m-%dT%H%M%SZ)}

# ----------------------------------------------------------------------- preflight: refuse early
#
# All six checks happen before anything is created or dumped, so a misconfigured timer costs a log
# line rather than a half-written set.

[ -n "$BUCKET" ] || refuse backup.bucket_not_configured \
    "set OAF_BACKUP_SPACES_BUCKET to the destination, for example s3://oaf-backups/hosted." \
    "It must be a private bucket: postgres.dump is unencrypted and holds every row."

command -v "$UPLOAD" >/dev/null 2>&1 || refuse backup.upload_tool_missing \
    "the upload client '$UPLOAD' is not on PATH." \
    "Install an AWS-CLI-compatible client, or name another one in OAF_BACKUP_UPLOAD_CMD."

command -v "$ADMIN" >/dev/null 2>&1 || refuse backup.admin_tool_missing \
    "'$ADMIN' is not on PATH. Install the oaf-admin of the install's api commit" \
    "(docs/operations/backup-restore.md), or name it in OAF_BACKUP_ADMIN_CMD."

[ -n "${OAF_MAINT_URL:-}" ] || refuse backup.maint_url_not_set \
    "OAF_MAINT_URL is unset, so 'backup --no-prompt' has no oaf_maint password and a timer has no" \
    "terminal to be asked at. Set it in this one command's environment, never on a command line."

# Checked here rather than left to `oaf-admin backup`, which reports it as every referenced object
# being missing from the store -- a sentence about the data when the fault is in the environment.
#
# Presence is not enough: the close step deletes the session's folder, so a variable left over from
# a previous run names a path that is gone and would pass a -n check. The store must also not be a
# symlink, because the store refuses a symlinked root and would fail after the dump rather than here.
[ -n "${OAF_FILES_DIR:-}" ] || refuse backup.files_dir_not_set \
    "OAF_FILES_DIR is unset, so the object store is not open to this run and every object the" \
    "snapshot references would be reported missing. Open a maintenance session first" \
    "(docs/operations/backup-restore.md)."

[ -L "$OAF_FILES_DIR" ] && refuse backup.files_dir_not_usable \
    "OAF_FILES_DIR ($OAF_FILES_DIR) is a symlink. The object store refuses a symlinked root," \
    "so this would fail after the database had been dumped. Name the directory itself."

[ -d "$OAF_FILES_DIR" ] || refuse backup.files_dir_not_usable \
    "OAF_FILES_DIR ($OAF_FILES_DIR) is not an existing directory. A maintenance session that has" \
    "been closed leaves this variable naming a folder it deleted; open one first" \
    "(docs/operations/backup-restore.md)."

OUT="$LOCAL_ROOT/$STAMP"

# `oaf-admin backup` creates --out and refuses a path that exists, even an empty one: reusing a
# directory could leave behind a sealed key the new set no longer carries, or mix two runs into a
# set that looks whole. Check it here too, so the reason is named rather than inferred from the
# command's own output, and so this script never deletes or empties a directory it did not make.
[ ! -e "$OUT" ] || refuse backup.output_directory_exists \
    "$OUT is already there. Each run needs a directory of its own; nothing here is reused or" \
    "removed. Give this run a different OAF_BACKUP_STAMP, or move the old set out of the way."

# `mkdir -m` sets the mode only when it creates the directory, so it says nothing about one that is
# already there. Check that case rather than assuming, and refuse rather than chmod.
if [ -e "$LOCAL_ROOT" ]; then
    found=$(stat -c '%a' "$LOCAL_ROOT" 2>/dev/null \
        || stat -f '%Lp' "$LOCAL_ROOT" 2>/dev/null \
        || printf '')
    [ -n "$found" ] || refuse backup.staging_dir_mode_unknown \
        "the mode of $LOCAL_ROOT could not be read, so it could not be checked. Could-not-look is" \
        "not the same answer as nothing-is-wrong, and the dump would land there unencrypted."
    group_other=$(printf '%s' "$found" | sed 's/.*\(..\)$/\1/')
    [ "$group_other" = "00" ] || refuse backup.staging_dir_too_permissive \
        "$LOCAL_ROOT is mode $found: a group or other bit is set, and postgres.dump would land" \
        "there unencrypted, holding every row. Nothing here is chmod-ed for you -- a wider staging" \
        "directory is somebody's mistake or somebody else's directory. Make it 0700, or point" \
        "OAF_BACKUP_LOCAL_DIR somewhere only this operator can read."
fi

# Belt and braces: with the umask above this is already 0700, so no test can tell the two apart.
# It is here for the edit that removes the umask, which the tests WOULD catch.
mkdir -p -m 700 "$LOCAL_ROOT"

# --------------------------------------------------------------------------------- take the backup

note "taking a backup into $OUT"
"$ADMIN" backup --out "$OUT" --no-prompt || refuse backup.command_failed \
    "'$ADMIN backup' exited non-zero. Anything it wrote is left at $OUT, and its own record of the" \
    "run stays open, which reads as started-and-never-finished rather than as a success."

for required in manifest.json postgres.dump; do
    [ -f "$OUT/$required" ] || refuse backup.set_incomplete \
        "$OUT has no $required, so this is not a whole backup set and must not be uploaded as one." \
        "It is left on the host."
done

# -------------------------------------------------------------------------------------- upload it

case $BUCKET in
    s3://*) BASE=$BUCKET ;;
    *) BASE="s3://$BUCKET" ;;
esac
BASE=${BASE%/}
DEST="$BASE/$STAMP"

# The object keys the listing will print: everything after `s3://<bucket>/`.
without_scheme=${DEST#s3://}
KEY_PREFIX=${without_scheme#*/}

note "uploading $OUT to $DEST"
"$UPLOAD" s3 sync "$OUT" "$DEST" --endpoint-url "$ENDPOINT" --only-show-errors \
    || refuse backup.upload_failed \
        "'$UPLOAD s3 sync' exited non-zero. The local set is kept at $OUT; rerun with the same" \
        "OAF_BACKUP_STAMP once the cause is fixed, after moving $OUT aside."

# ------------------------------------------------------- confirm it arrived, by listing it back
#
# The exit status of the sync is not the confirmation. What is checked is that every file of the
# local set has a key in the remote listing: the question is asked against the list of things that
# must be there, so an empty or truncated listing fails rather than passing for want of errors.

local_list="$OUT/.upload-local-list"
remote_list="$OUT/.upload-remote-list"
missing_list="$OUT/.upload-missing-list"

(cd "$OUT" && find . -type f ! -name '.upload-*-list' | sed 's|^\./||' | LC_ALL=C sort) > "$local_list"

[ -s "$local_list" ] && note "confirming $(wc -l < "$local_list" | tr -d ' ') object(s)"

"$UPLOAD" s3 ls --recursive "$DEST/" --endpoint-url "$ENDPOINT" > "$remote_list.raw" \
    || refuse backup.listing_failed \
        "'$UPLOAD s3 ls' could not read $DEST. The upload is unconfirmed, so the local set is kept" \
        "at $OUT. Could-not-look is not the same answer as nothing-is-wrong."

# Each row is `<date> <time> <size> <key>`; the key may contain spaces, so drop three fields rather
# than taking the fourth.
awk '{ $1=""; $2=""; $3=""; sub(/^ +/, ""); if (length($0)) print }' "$remote_list.raw" \
    | sed "s|^$KEY_PREFIX/||" | LC_ALL=C sort > "$remote_list"

comm -23 "$local_list" "$remote_list" > "$missing_list"
if [ -s "$missing_list" ]; then
    note "not in $DEST:"
    sed 's/^/  /' "$missing_list" >&2
    refuse backup.upload_not_confirmed \
        "$(wc -l < "$missing_list" | tr -d ' ') file(s) of the set are not in the remote listing." \
        "The local set is kept at $OUT. Nothing is deleted on an unconfirmed upload."
fi

# ------------------------------------------- the upload is confirmed: now the local copy may go
#
# Only here. Before this line the local set is the only copy that is known to exist.

note "upload confirmed: every file of the set is in $DEST"
rm -rf "$OUT"
note "local copy removed from $OUT"
note "backup complete: $DEST"
