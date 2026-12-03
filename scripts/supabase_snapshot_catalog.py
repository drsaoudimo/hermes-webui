#!/usr/bin/env python3
"""Experimental versioned snapshots using Supabase Storage and Postgres.

Manual test utility only; not connected to Docker startup or shutdown.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tarfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

if __package__:
    from . import render_state_backup as backup
else:
    import render_state_backup as backup


class Catalog:
    """PostgREST access to metadata only; conversation contents stay encrypted."""

    def __init__(self, store: backup.Storage):
        self.url = store.url.split("/storage/v1/object/", 1)[0] + "/rest/v1/hermes_snapshot_catalog"
        self.secret = store.secret

    def request(self, method: str, data: bytes | None = None, *, query: str = "") -> bytes:
        request = urllib.request.Request(self.url + query, data=data, method=method, headers={
            "Authorization": "Bearer " + self.secret,
            "apikey": self.secret,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Prefer": "return=minimal",
        })
        try:
            with urllib.request.build_opener(backup._NoRedirect()).open(request, timeout=30) as response:
                result = response.read(65537)
                if len(result) > 65536:
                    raise ValueError("catalog response too large")
                return result
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Supabase catalog request failed (HTTP {exc.code})") from None
        except urllib.error.URLError:
            raise RuntimeError("Supabase catalog connection failed") from None

    def record(self, row: dict) -> None:
        self.request("POST", json.dumps(row).encode("utf-8"))

    def count(self) -> int:
        """Request an exact server-side count; fail closed if it is unavailable."""
        request = urllib.request.Request(
            self.url + "?select=snapshot_id", method="HEAD", headers={
                "Authorization": "Bearer " + self.secret,
                "apikey": self.secret,
                "Prefer": "count=exact",
                "Range": "0-0",
            },
        )
        try:
            with urllib.request.build_opener(backup._NoRedirect()).open(request, timeout=30) as response:
                content_range = response.headers.get("Content-Range", "")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Supabase catalog count failed (HTTP {exc.code})") from None
        except urllib.error.URLError:
            raise RuntimeError("Supabase catalog connection failed") from None
        match = re.fullmatch(r"(?:\d+-\d+|\*)/(\d+)", content_range)
        if not match:
            raise ValueError("Supabase did not return an exact catalog count")
        return int(match.group(1))

    def latest(self) -> dict:
        raw = self.request("GET", query="?select=snapshot_id,size_bytes,sha256,created_at&order=created_at.desc,snapshot_id.desc&limit=1")
        rows = json.loads(raw)
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise ValueError("catalog has no valid latest snapshot")
        return rows[0]


def _validated_row(row: dict) -> tuple[str, int, str]:
    snapshot_id = row.get("snapshot_id")
    size = row.get("size_bytes")
    digest = row.get("sha256")
    if not isinstance(snapshot_id, str) or not re.fullmatch(r"[0-9a-f]{32}", snapshot_id):
        raise ValueError("invalid snapshot id")
    if type(size) is not int or not 1 <= size <= backup.MAX_TOKEN:
        raise ValueError("invalid snapshot size")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("invalid snapshot hash")
    return snapshot_id, size, digest


def upload_version(home: Path, key: bytes, store: backup.Storage, catalog: Catalog, *, max_versions: int = 144) -> str:
    """Publish an immutable version, refusing new uploads at the catalog cap.

    The cap preserves existing snapshots rather than deleting them. It requires
    one writer, does not count orphan objects, and is not a storage quota.
    A failure publishing metadata may leave an orphan object; never delete it
    automatically because an ambiguous response may hide a successful commit.
    """
    if type(max_versions) is not int or not 2 <= max_versions <= 1440:
        raise ValueError("max_versions must be between 2 and 1440")
    if catalog.count() >= max_versions:
        raise RuntimeError("snapshot version limit reached; review retention before another upload")
    data = backup.make_snapshot(home, key)
    snapshot_id = uuid.uuid4().hex
    row = {"snapshot_id": snapshot_id, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    _validated_row(row)
    store.request("POST", data, object_name=f"snapshots/{snapshot_id}.fernet", upsert=False)
    catalog.record(row)
    return snapshot_id


def restore_latest(home: Path, key: bytes, store: backup.Storage, catalog: Catalog) -> int:
    """Restore the newest catalogued version or fail without writing state."""
    snapshot_id, size, digest = _validated_row(catalog.latest())
    data = store.request("GET", object_name=f"snapshots/{snapshot_id}.fernet")
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("snapshot integrity check failed")
    return backup.restore_snapshot(home, key, data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("backup", "restore"))
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("--max-versions", type=int, default=144,
                        help="refuse new uploads at this catalog count (2–1440; default 144)")
    args = parser.parse_args()
    try:
        key = os.environ["HERMES_BACKUP_KEY"].encode("ascii")
        Fernet(key)
        store = backup.Storage(os.environ["SUPABASE_URL"], os.environ["SUPABASE_BUCKET"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
        catalog = Catalog(store)
        if args.action == "restore":
            print(f"Restored {restore_latest(args.home, key, store, catalog)} files")
        else:
            print(f"Uploaded snapshot {upload_version(args.home, key, store, catalog, max_versions=args.max_versions)}")
        return 0
    except (KeyError, ValueError, RuntimeError, OSError, sqlite3.Error, tarfile.TarError, InvalidToken) as exc:
        print(f"Snapshot operation failed: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
