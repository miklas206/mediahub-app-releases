"""Build the signed MediaHub package catalog from the signed app indexes."""

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from fetch import APPS, RELEASE_KEY, number

CHANNEL = Path(__file__).resolve().parent
SCHEMA = "mediahub-packages/v1"
KEY_ID = hashlib.sha256(RELEASE_KEY).hexdigest()[:16]
NAME = "catalog-v1.json"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def verified(path):
    value = json.loads(path.read_bytes())
    signature = base64.b64decode(value.pop("signature"), validate=True)
    if len(signature) != 64:
        raise ValueError("Invalid Ed25519 signature")
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work)
        (folder / "body").write_bytes(canonical(value))
        (folder / "pub").write_bytes(RELEASE_KEY)
        (folder / "signature").write_bytes(signature)
        process = subprocess.run(
            [
                "openssl",
                "pkeyutl",
                "-verify",
                "-rawin",
                "-pubin",
                "-inkey",
                str(folder / "pub"),
                "-sigfile",
                str(folder / "signature"),
                "-in",
                str(folder / "body"),
            ],
            check=False,
            capture_output=True,
        )
        if process.returncode:
            raise ValueError("Untrusted package or catalog signature")
    return value


def entries(root):
    rows = []
    for app in sorted(APPS):
        data = verified(root / "apps" / (app + ".json"))
        if (
            set(data) != {"app", "version", "minimumHub", "sourceCommit", "sha256"}
            or data["app"] != app
        ):
            raise ValueError("Unexpected package fields")
        number(data["version"])
        number(data["minimumHub"])
        if not re.fullmatch(r"[a-f0-9]{64}", data["sha256"]) or not re.fullmatch(
            r"[a-f0-9]{40}", data["sourceCommit"]
        ):
            raise ValueError("Invalid package identity")
        rows.append({**data, "minimumInstaller": 1})
    return rows


def build(root=CHANNEL, signing_key=None):
    target = root / NAME
    apps = entries(root)
    previous = verified(target) if target.exists() else None
    if previous:
        if (
            previous["keyId"] != KEY_ID
            or previous["schema"] != SCHEMA
            or type(previous["sequence"]) is not int
            or previous["sequence"] < 1
            or type(previous["publishedAt"]) is not int
        ):
            raise ValueError("Catalog metadata changed")
        if previous["apps"] == apps:
            return target
        old = {r["app"]: r for r in previous["apps"]}
        for row in apps:
            was = old.get(row["app"])
            if was and row != was and number(row["version"]) <= number(was["version"]):
                raise ValueError(
                    "Publish a higher package version before changing its identity"
                )
    if not signing_key:
        raise ValueError("The signed catalog is missing or out of date")
    public = subprocess.check_output(
        ["openssl", "pkey", "-in", str(signing_key), "-pubout"]
    )
    if public != RELEASE_KEY:
        raise ValueError("Incorrect release signing key")
    data = {
        "schema": SCHEMA,
        "sequence": (previous["sequence"] + 1 if previous else 1),
        "publishedAt": int(time.time()),
        "keyId": KEY_ID,
        "apps": apps,
    }
    if previous and data["publishedAt"] < previous["publishedAt"]:
        raise ValueError("Publication time moved backwards")
    with tempfile.TemporaryDirectory(dir=root) as work:
        source = Path(work) / "canonical"
        source.write_bytes(canonical(data))
        signature = subprocess.check_output(
            [
                "openssl",
                "pkeyutl",
                "-sign",
                "-rawin",
                "-inkey",
                str(signing_key),
                "-in",
                str(source),
            ]
        )
        payload = Path(work) / NAME
        payload.write_text(
            json.dumps(
                {**data, "signature": base64.b64encode(signature).decode("ascii")},
                indent=2,
            )
            + "\n"
        )
        if verified(payload) != data:
            raise ValueError("Catalog signature did not round-trip")
        os.replace(payload, target)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signing-key", type=Path)
    args = parser.parse_args()
    catalog = build(signing_key=args.signing_key)
    print("Verified", catalog.name, "revision", verified(catalog)["sequence"])
