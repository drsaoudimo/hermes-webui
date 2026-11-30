#!/usr/bin/env python3
"""Offline-only lifecycle prototype; not connected to the Render container.

A real deployment must implement a fenced writer lease and use it atomically
when publishing catalog metadata. Calling this coordinator with a dummy guard
is NOT safe for production and does not solve overlapping deployments.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

if __package__:
    from . import render_state_backup as backup
    from . import supabase_snapshot_catalog as snapshots
else:
    import render_state_backup as backup
    import supabase_snapshot_catalog as snapshots


class WriterGuard(Protocol):
    def check(self) -> None:
        """Raise unless the caller still holds the exclusive writer lease."""


class BackupLifecycle:
    """Conservative orchestration building block for a future fenced deployment."""

    def __init__(self, home: Path, key: bytes, store, catalog, guard: WriterGuard):
        self.home = home
        self.key = key
        self.store = store
        self.catalog = catalog
        self.guard = guard
        self._ready = False

    def prepare(self, *, allow_empty_bootstrap: bool = False) -> str:
        """Restore before starting any Agent; never bootstrap on an error."""
        self._ready = False
        self.guard.check()
        count = self.catalog.count()
        if type(count) is not int or count < 0:
            raise ValueError("invalid catalog count")
        if count == 0:
            if not allow_empty_bootstrap:
                raise RuntimeError("empty catalog requires explicit bootstrap")
            # Bootstrap must be deliberate and must never merge with existing
            # backup paths. A real integration must additionally distinguish a
            # truly new bucket from an accidentally emptied one.
            for root in (backup.DATABASE, *backup.ROOTS):
                path = self.home / root
                if path.exists() or path.is_symlink():
                    raise RuntimeError("bootstrap requires empty state paths")
            result = "bootstrap"
        else:
            snapshots.restore_latest(self.home, self.key, self.store, self.catalog)
            result = "restored"
        self.guard.check()
        self._ready = True
        return result

    def backup_once(self, *, max_versions: int = 144) -> str:
        if not self._ready:
            raise RuntimeError("restore or explicit bootstrap must succeed before backup")
        self.guard.check()
        # An atomic server-side fenced catalog publish is still required:
        # a local check here cannot prevent a stale writer publishing later.
        return snapshots.upload_version(self.home, self.key, self.store, self.catalog, max_versions=max_versions)

    def run_until_stopped(self, stop_event, *, interval: int = 600, max_versions: int = 144) -> None:
        """Wait between attempts; callers must externally monitor failures."""
        if not self._ready:
            raise RuntimeError("restore or explicit bootstrap must succeed before backup")
        if type(interval) is not int or interval < 60:
            raise ValueError("interval must be at least 60 seconds")
        while not stop_event.wait(interval):
            try:
                ident = self.backup_once(max_versions=max_versions)
                print(f"Snapshot published: {ident}", flush=True)
            except Exception as exc:
                print(f"Snapshot failed: {type(exc).__name__}", file=sys.stderr, flush=True)
