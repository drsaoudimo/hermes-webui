#!/usr/bin/env python3
"""Manual isolated Storage round trip, never invoked by the Render image.

Uses synthetic data and an ephemeral encryption key. The bucket must be a
separate disposable bucket whose name ends in -test. This checks Storage and
snapshot encoding only, not the version catalog or Render integration.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from cryptography.fernet import Fernet

if __package__:
    from . import render_state_backup as backup
else:
    import render_state_backup as backup


def delete_test_object(store: backup.Storage, object_name: str) -> None:
    """Delete only the single randomly named test object through Storage API."""
    if not re.fullmatch(r"snapshots/[0-9a-f]{32}\.fernet", object_name):
        raise ValueError("invalid test object name")
    bucket_url = store.url.rsplit("/", 1)[0]
    bucket = bucket_url.rsplit("/", 1)[-1]
    if not bucket.endswith("-test"):
        raise ValueError("use a separate disposable bucket ending in -test")
    request = urllib.request.Request(
        bucket_url, method="DELETE", data=json.dumps({"prefixes": [object_name]}).encode(),
        headers={"Authorization": "Bearer " + store.secret, "apikey": store.secret,
                 "Content-Type": "application/json"},
    )
    try:
        with urllib.request.build_opener(backup._NoRedirect()).open(request, timeout=30) as response:
            result = response.read(65537)
            if len(result) > 65536:
                raise ValueError("Storage deletion response too large")
            deleted = json.loads(result)
            # Storage API may return bucket-prefixed or bare object names.
            if (not isinstance(deleted, list) or len(deleted) != 1 or
                    not isinstance(deleted[0], dict) or
                    deleted[0].get("name") not in (object_name, bucket + "/" + object_name)):
                raise RuntimeError("Storage did not confirm removal of the test object")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Supabase test cleanup failed (HTTP {exc.code})") from None
    except urllib.error.URLError:
        raise RuntimeError("Supabase test cleanup connection failed") from None


def run_smoke(store: backup.Storage) -> None:
    bucket = store.url.rsplit("/", 2)[-2]
    if not bucket.endswith("-test"):
        raise ValueError("use a separate disposable bucket ending in -test")
    key = Fernet.generate_key()
    object_name = f"snapshots/{uuid.uuid4().hex}.fernet"
    with tempfile.TemporaryDirectory(prefix="hermes-storage-smoke-") as directory:
        source = Path(directory) / "source"
        source.mkdir()
        with sqlite3.connect(source / "state.db") as db:
            db.execute("CREATE TABLE smoke (value TEXT NOT NULL)")
            db.execute("INSERT INTO smoke VALUES ('synthetic test data')")
        (source / "memories").mkdir()
        (source / "memories" / "MEMORY.md").write_text("synthetic memory", encoding="utf-8")
        blob = backup.make_snapshot(source, key)
        # No upsert: this cannot intentionally overwrite an existing object.
        store.request("POST", blob, object_name=object_name, upsert=False)
        try:
            downloaded = store.request("GET", object_name=object_name)
            if downloaded != blob:
                raise ValueError("downloaded ciphertext differs from upload")
            target = Path(directory) / "restored"
            backup.restore_snapshot(target, key, downloaded)
            if (target / "memories" / "MEMORY.md").read_text(encoding="utf-8") != "synthetic memory":
                raise ValueError("restored memory mismatch")
            with sqlite3.connect(f"{(target / 'state.db').resolve().as_uri()}?mode=ro", uri=True) as db:
                if db.execute("SELECT value FROM smoke").fetchone() != ("synthetic test data",):
                    raise ValueError("restored database mismatch")
        finally:
            delete_test_object(store, object_name)


def main() -> int:
    try:
        if os.environ.get("HERMES_SUPABASE_SMOKE_TEST") != "1":
            raise ValueError("explicit isolated test opt-in required")
        store = backup.Storage(os.environ["SUPABASE_URL"], os.environ["SUPABASE_TEST_BUCKET"],
                               os.environ["SUPABASE_SERVICE_ROLE_KEY"])
        run_smoke(store)
        print("Synthetic encrypted Storage upload, download, restore and cleanup succeeded.")
        return 0
    except Exception as exc:
        # Never print provider responses, secrets, data, or tracebacks.
        print(f"Storage smoke test failed: {type(exc).__name__}; inspect the test bucket for orphan objects.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
