# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 AInvirion - Xpertians

"""Signs the packages-suite's extension packages, inside the release's api image (oaf-kernel#185).

Run by `pkg_fixture.py` as `python -I - <out dir>` in a throwaway container of the pinned api image
with no network, so the archive, the identity digest and the signatures come from the kernel the
install itself verifies with (`oaf_kernel.packages`), never from a second implementation here.

The root and the publisher key are made fresh in this process from `os.urandom` and never leave it:
only their public halves do, inside the certificate and as the root's fingerprint, which the test
pins through the operator's trust routes. They are test keys for one throwaway install.

stdin: {"publisher": "acme", "packages": [{"name": "acme/echo", "version": "1.0.0", "tool": "acme.echo"}, ...]}
writes, per package, `<stem>.oafx`, `<stem>.sig` and `<stem>.cert` under the out dir, and prints
{"root_fingerprint": ..., "packages": [{"name", "version", "tool", "identity", "stem"}, ...]}.
"""

import io
import json
import os
import sys
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from oaf_kernel.packages.identity import identity_digest
from oaf_kernel.packages.manifest import MANIFEST_FILE, load_manifest
from oaf_kernel.packages.verify import (
    CERTIFICATE_PAYLOAD_TYPE,
    PACKAGE_PAYLOAD_TYPE,
    certificate_payload,
    envelope_bytes,
    identity_payload,
    pae,
    root_fingerprint,
)

NOT_BEFORE = datetime(2026, 1, 1, tzinfo=UTC)
NOT_AFTER = datetime(2126, 1, 1, tzinfo=UTC)
KEY_ID = "e2e-1"


def _raw(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def _manifest(name: str, version: str, tool: str) -> dict:
    return {
        "name": name,
        "version": version,
        "manifest_schema_version": 1,
        "min_platform_version": "0.1.0",
        "runtime": "python",
        "architectures": ["x86_64"],
        "python": "cp312",
        "abi": "manylinux_2_28_x86_64",
        "tools": [{
            "name": tool,
            "description": "Echoes its input (packages E2E).",
            "schema_version": 1,
            "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}},
            "output_schema": {"type": "object", "properties": {"text": {"type": "string"}}},
            "effect": "read",
        }],
    }


def _files(manifest: dict) -> dict[str, tuple[bytes, int]]:
    stem = manifest["name"].replace("/", "_")
    return {
        MANIFEST_FILE: (json.dumps(manifest, indent=2, sort_keys=True).encode() + b"\n", 0o644),
        f"wheels/{stem}-{manifest['version']}-py3-none-any.whl": (b"PK\x03\x04 planted, never run\n", 0o644),
        "bin/start": (b"#!/bin/sh\nexit 0\n", 0o755),
    }


def main() -> None:
    out = Path(sys.argv[1])
    spec = json.load(sys.stdin)
    publisher = spec["publisher"]
    root, signer = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    fingerprint = root_fingerprint(_raw(root))
    cert_payload = certificate_payload(
        publisher=publisher, key_id=KEY_ID, public_key=_raw(signer),
        not_before=NOT_BEFORE, not_after=NOT_AFTER, root_public_key=_raw(root))
    certificate = envelope_bytes(
        CERTIFICATE_PAYLOAD_TYPE, cert_payload,
        [(fingerprint, root.sign(pae(CERTIFICATE_PAYLOAD_TYPE, cert_payload)))])
    answer = {"root_fingerprint": fingerprint, "packages": []}
    for item in spec["packages"]:
        manifest = _manifest(item["name"], item["version"], item["tool"])
        files = _files(manifest)
        with tempfile.TemporaryDirectory() as scratch:
            tree = Path(scratch) / "tree"
            for path, (data, mode) in files.items():
                target = tree.joinpath(*path.split("/"))
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                target.chmod(mode)
            load_manifest(tree)  # the install's own parse: a manifest it refuses fails here first
            identity = identity_digest(tree)
        stem = f"{item['name'].replace('/', '-')}-{item['version']}"
        with tarfile.open(out / f"{stem}.oafx", mode="w", format=tarfile.PAX_FORMAT) as tar:
            for path, (data, mode) in sorted(files.items()):
                info = tarfile.TarInfo(path)
                info.mode, info.mtime, info.uid, info.gid = mode, 0, 0, 0
                info.uname = info.gname = ""
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        payload = identity_payload(identity, item["name"], item["version"])
        signature = envelope_bytes(
            PACKAGE_PAYLOAD_TYPE, payload, [(KEY_ID, signer.sign(pae(PACKAGE_PAYLOAD_TYPE, payload)))])
        (out / f"{stem}.sig").write_bytes(signature)
        (out / f"{stem}.cert").write_bytes(certificate)
        answer["packages"].append({**item, "identity": identity, "stem": stem})
    print(json.dumps(answer))


if __name__ == "__main__":
    os.umask(0o022)
    main()
