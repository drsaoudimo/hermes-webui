#!/usr/bin/env python3
"""Experimental encrypted, allowlisted Hermes snapshot to Supabase Storage.

This is a manual building block, not a Render entrypoint. See docs/render-backup.md.
"""
from __future__ import annotations

import argparse
import io
import os
import sqlite3
import stat
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

from cryptography.fernet import Fernet, InvalidToken

# Bound memory use on small Render instances; fail rather than publish a partial backup.
MAX_RAW = 16 * 1024 * 1024
MAX_TOKEN = 32 * 1024 * 1024
ROOTS = ("memories", "webui/sessions")
DATABASE = "state.db"


def allowed(name: str) -> bool:
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in (".", "..") for part in name.split("/")):
        return False
    return name == DATABASE or any(name.startswith(root + "/") for root in ROOTS)


def _walk(root: Path, relative: str):
    directory = root / relative
    if any((root.joinpath(*PurePosixPath(relative).parts[:i])).is_symlink()
           for i in range(1, len(PurePosixPath(relative).parts) + 1)):
        raise ValueError("symlinks are not supported in backup paths")
    if not directory.exists():
        return
    for current, dirs, files in os.walk(directory, followlinks=False):
        for name in dirs + files:
            path = Path(current) / name
            if path.is_symlink():
                raise ValueError("symlinks are not supported in backup paths")
        for name in sorted(files):
            path = Path(current) / name
            if not path.is_file():
                raise ValueError("non-regular file in backup paths")
            yield path.relative_to(root).as_posix(), path


def _sqlite_copy(path: Path, dest: Path) -> None:
    if path.is_symlink() or not path.is_file():
        raise ValueError("state.db must be a regular file")
    uri = path.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=5) as source, sqlite3.connect(dest) as target:
        source.backup(target)


def _read_stable_file(path: Path, limit: int) -> bytes:
    """Reject a file changed or replaced while it is being read.

    This does not make separate files and the SQLite snapshot one transaction.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        before = os.fstat(handle.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("snapshot input is not a regular file")
        data = handle.read(limit + 1)
        if len(data) > limit:
            raise ValueError("snapshot exceeds the 16 MiB uncompressed limit")
        after = os.fstat(handle.fileno())
        current = path.stat(follow_symlinks=False)
        fields = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        if fields(before) != fields(after) or fields(after) != fields(current) or len(data) != after.st_size:
            raise ValueError("snapshot input changed while being read")
        return data


def make_snapshot(home: Path, key: bytes) -> bytes:
    """Make an encrypted snapshot, or raise without producing a partial one."""
    home = home.resolve()
    files = list(_walk(home, ROOTS[0])) + list(_walk(home, ROOTS[1]))
    db = home / DATABASE
    with tempfile.TemporaryDirectory() as temp:
        if db.exists() or db.is_symlink():
            db_copy = Path(temp) / DATABASE
            _sqlite_copy(db, db_copy)
            files.append((DATABASE, db_copy))
        if not files:
            raise ValueError("refusing to replace a snapshot with empty state")
        output = io.BytesIO()
        total = 0
        with tarfile.open(fileobj=output, mode="w:gz") as archive:
            for name, path in sorted(files):
                if not allowed(name):
                    raise ValueError("unexpected snapshot path")
                # Refuse partial or concurrently modified files rather than
                # publishing a silently inconsistent copy.
                data = _read_stable_file(path, MAX_RAW - total)
                total += len(data)
                info = tarfile.TarInfo(name)
                info.size, info.mode, info.mtime = len(data), 0o600, 0
                archive.addfile(info, io.BytesIO(data))
        return Fernet(key).encrypt(output.getvalue())


def restore_snapshot(home: Path, key: bytes, token: bytes) -> int:
    """Restore only into an empty destination, before any Hermes process starts."""
    if len(token) > MAX_TOKEN:
        raise ValueError("snapshot exceeds download limit")
    plain = Fernet(key).decrypt(token)
    entries: dict[str, bytes] = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz") as archive:
        for entry in archive:
            name = entry.name
            if not entry.isfile() or not allowed(name) or name in entries:
                raise ValueError("invalid snapshot entry")
            total += entry.size
            if total > MAX_RAW:
                raise ValueError("snapshot exceeds uncompressed limit")
            stream = archive.extractfile(entry)
            if stream is None:
                raise ValueError("unreadable snapshot entry")
            data = stream.read(entry.size + 1)
            if len(data) != entry.size:
                raise ValueError("incomplete snapshot entry")
            entries[name] = data
    if not entries:
        raise ValueError("empty snapshot")
    for name in entries:
        if any(parent.as_posix() in entries for parent in PurePosixPath(name).parents):
            raise ValueError("conflicting snapshot entries")
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Reject pre-existing targets and symlinked parent directories. Never merge
    # an older remote snapshot into potentially newer local state.
    for root in (DATABASE, *ROOTS):
        candidate = home / root
        if candidate.exists() or candidate.is_symlink():
            raise ValueError("restore requires empty backup destination paths")
        if any(p.is_symlink() for p in candidate.parents if p != home.parent):
            raise ValueError("symlinked restore parent")
    # Stage all files on the same filesystem before publishing any root. A
    # normal write or rename error then cannot leave half-written files at the
    # destination. This is not crash-atomic across roots: callers must stop all
    # writers and inspect/clean a partial restore after process or machine death.
    with tempfile.TemporaryDirectory(prefix=".snapshot-restore-", dir=home) as temp:
        staging = Path(temp)
        for name, data in entries.items():
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with target.open("xb") as handle:
                os.chmod(target, 0o600)
                handle.write(data)

        published = []
        created_webui = False
        try:
            for root in (DATABASE, *ROOTS):
                source = staging / root
                if not source.exists():
                    continue
                target = home / root
                # This is not a lock. The operator must prevent other processes
                # from creating or changing paths throughout the restore.
                if target.exists() or target.is_symlink():
                    raise ValueError("restore requires empty backup destination paths")
                if root == "webui/sessions" and not target.parent.exists():
                    target.parent.mkdir(mode=0o700)
                    created_webui = True
                os.rename(source, target)
                published.append((target, source))
        except BaseException:
            rollback_failed = False
            for target, source in reversed(published):
                try:
                    os.rename(target, source)
                except OSError:
                    rollback_failed = True
            if created_webui:
                try:
                    (home / "webui").rmdir()
                except OSError:
                    pass
            if rollback_failed:
                raise RuntimeError("restore rollback failed; inspect destination before retrying") from None
            raise
    return len(entries)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Storage:
    def __init__(self, url: str, bucket: str, secret: str):
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".supabase.co") or parsed.path not in ("", "/") or parsed.query or parsed.fragment or parsed.username or parsed.password or parsed.port:
            raise ValueError("SUPABASE_URL must be an HTTPS Supabase project URL")
        if not bucket or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for c in bucket):
            raise ValueError("invalid private bucket name")
        if not secret:
            raise ValueError("SUPABASE_SERVICE_ROLE_KEY is required")
        self.url = url.rstrip("/") + "/storage/v1/object/" + bucket + "/hermes-snapshot.fernet"
        self.secret = secret

    def request(self, method: str, data: bytes | None = None, *, object_name: str = "hermes-snapshot.fernet", upsert: bool = True) -> bytes:
        if object_name != "hermes-snapshot.fernet":
            import re
            if not re.fullmatch(r"snapshots/[0-9a-f]{32}\.fernet", object_name):
                raise ValueError("invalid snapshot object name")
        url = self.url.rsplit("/", 1)[0] + "/" + object_name
        if method == "GET":
            url = url.replace("/storage/v1/object/", "/storage/v1/object/authenticated/", 1)
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": "Bearer " + self.secret,
            "apikey": self.secret,
            "Content-Type": "application/octet-stream",
            "x-upsert": "true" if upsert else "false",
        })
        try:
            with urllib.request.build_opener(_NoRedirect()).open(req, timeout=30) as response:
                body = response.read(MAX_TOKEN + 1)
                if len(body) > MAX_TOKEN:
                    raise ValueError("storage response too large")
                return body
        except urllib.error.HTTPError as exc:
            # Do not print provider responses: they may contain sensitive information.
            raise RuntimeError(f"Supabase Storage request failed (HTTP {exc.code})") from None
        except urllib.error.URLError:
            raise RuntimeError("Supabase Storage connection failed") from None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("backup", "restore", "loop"))
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("--interval", type=int, default=300)
    args = parser.parse_args()
    try:
        if args.interval < 60:
            raise ValueError("interval must be at least 60 seconds")
        key = os.environ["HERMES_BACKUP_KEY"].encode("ascii")
        Fernet(key)  # Validate before any network operation.
        storage = Storage(os.environ["SUPABASE_URL"], os.environ["SUPABASE_BUCKET"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
        if args.action == "restore":
            print(f"Restored {restore_snapshot(args.home, key, storage.request('GET'))} files")
        elif args.action == "backup":
            storage.request("POST", make_snapshot(args.home, key))
            print("Encrypted snapshot uploaded")
        else:
            while True:
                try:
                    storage.request("POST", make_snapshot(args.home, key))
                    print("Encrypted snapshot uploaded", flush=True)
                except Exception as exc:
                    print(f"Snapshot failed: {type(exc).__name__}", file=sys.stderr, flush=True)
                time.sleep(args.interval)
        return 0
    except (KeyError, ValueError, RuntimeError, OSError, sqlite3.Error, tarfile.TarError, InvalidToken) as exc:
        print(f"Backup operation failed: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
