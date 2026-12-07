# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Plant the vault state the release gate's restore drill and upgrade check back up (glue#146).

Runs INSIDE a one-shot container of the release's api image, so every call below is that release's
own M3 code. scripts/gate_admin.py starts it on the gate's throwaway stack after the migrate steps,
the way a first run's step 3 would: a first master key, its sealed backup under a passphrase, and
the confirmation. Without them a drill has no key to open and proves nothing about keys.

The operator session is planted the way oaf-api's install harness plants one
(tests/commands/test_backup_on_install.py, `Operator.operator_session`): M3's class-O definers
check for a live session of an installation operator, and the setup screens that would create one
are a browser flow this gate does not drive.

Inputs, all from the container's environment and mounts, never from arguments:
  OAF_GATE_PASSPHRASE                  the passphrase the sealed backup is made under
  OAF_DATABASE_HOST/PORT/NAME          the stack's database
  /run/oaf/gate/admin.password         the cluster administrator (bootstrap's copy)
  /run/oaf/gate/oaf_app.password       the api's login
  /run/oaf/gate/oaf_vault_service.password
  OAF_MASTER_KEY_DIR                   the stack's master-key volume, read-write

Prints one line, `seeded <key id>`, and nothing secret.
"""

import asyncio
import hashlib
import os
import secrets
import sys
from datetime import timedelta
from pathlib import Path

import psycopg
from oaf_kernel.context import Actor, TenantContext
from oaf_kernel.ids import new_id, to_uuid
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr

from oaf_api.db.login import login_engine
from oaf_api.m03_vault.lifecycle import MasterKeys
from oaf_api.m03_vault.master import LocalFileMasterKey

SECRETS = Path("/run/oaf/gate")


def conninfo(user: str, password_file: str) -> str:
    return make_conninfo(
        "",
        host=os.environ["OAF_DATABASE_HOST"],
        port=os.environ["OAF_DATABASE_PORT"],
        dbname=os.environ["OAF_DATABASE_NAME"],
        user=user,
        password=(SECRETS / password_file).read_text().strip(),
    )


def operator_session() -> TenantContext:
    tenant, actor = new_id("ten"), new_id("usr")
    bearer = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
    user = to_uuid(actor, "usr")
    with psycopg.connect(conninfo("postgres", "admin.password"), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO oaf.credentials (hash, tenant_id, kind, subject_id, expires_at) "
            "VALUES (%s, %s, 'session', %s, now() + interval '1 hour')",
            (bearer, to_uuid(tenant, "ten"), user),
        )
        conn.execute(
            "INSERT INTO oaf.memberships (user_id, tenant_id, role) VALUES (%s, %s, 'owner')",
            (user, to_uuid(tenant, "ten")),
        )
        conn.execute(
            "INSERT INTO m01_identity.users (id, email, name) VALUES (%s, %s, 'Operator')",
            (user, f"{user.hex}@operator.test"),
        )
        conn.execute("INSERT INTO m01_identity.operators (user_id) VALUES (%s)", (user,))
    return TenantContext(
        tenant_id=tenant,
        actor=Actor(kind="user", id=actor),
        credential="session",
        credential_hash=SecretStr(bearer),
        source="ui",
        request_id=new_id("req"),
    )


async def seed(ctx: TenantContext, passphrase: SecretStr) -> str:
    key_dir = Path(os.environ["OAF_MASTER_KEY_DIR"])
    app = login_engine(conninfo("oaf_app", "oaf_app.password"))
    service = login_engine(conninfo("oaf_vault_service", "oaf_vault_service.password"))

    async def discard(_entry: object) -> None:
        return None

    keys = MasterKeys(
        app=app,
        service=service,
        master=LocalFileMasterKey(key_dir),
        backup_dir=key_dir,
        kms=False,
        rotation_period=timedelta(days=365),
        retention=timedelta(days=35),
        audit=discard,
    )
    try:
        info = await keys.create_initial_master_key(ctx)
        sealed = await keys.export_sealed_backup(ctx, info.key_id, passphrase)
        confirmed = await keys.confirm_backup(ctx, sealed, passphrase)
        if confirmed.backup_confirmed_at is None:
            sys.exit(f"{info.key_id}: the sealed backup was not confirmed")
        return info.key_id
    finally:
        await app.dispose()
        await service.dispose()


def main() -> int:
    phrase = os.environ.get("OAF_GATE_PASSPHRASE", "")
    if len(phrase) < 16:
        print("gate seed: OAF_GATE_PASSPHRASE is missing or short", file=sys.stderr)
        return 2
    key_id = asyncio.run(seed(operator_session(), SecretStr(phrase)))
    print(f"seeded {key_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
