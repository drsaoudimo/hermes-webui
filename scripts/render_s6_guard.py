#!/usr/bin/env python3
"""Candidate s6 backup guard. Not installed in the current Docker image.

This deliberately refuses an empty catalog and never performs bootstrap during
startup. The separate bootstrap prototype is not deployed or live-tested. The
s6 service must halt the container whenever this process exits. This file alone
does not provide process supervision or a security boundary.
"""
from __future__ import annotations

import os
import signal
import sys
import threading
from pathlib import Path

from cryptography.fernet import Fernet

if __package__:
    from . import render_backup_supervisor as timing
    from . import render_state_backup as backup
    from . import supabase_snapshot_catalog as snapshots
    from . import supabase_writer_lease as writer
else:
    import render_backup_supervisor as timing
    import render_state_backup as backup
    import supabase_snapshot_catalog as snapshots
    import supabase_writer_lease as writer


def restore_after_stage2(home: Path, key: bytes, store, catalog, lease) -> None:
    """Restore before services; remove only stage2's empty memories directory.

    This does not bootstrap an empty catalog and never removes populated paths.
    """
    lease._check_store(store)
    if not lease.is_initialized():
        raise RuntimeError('backup has not been initialized')
    count = catalog.count()
    if type(count) is not int or count < 0:
        raise ValueError('invalid catalog count')
    if count == 0:
        raise RuntimeError('empty catalog requires separately designed bootstrap')
    if home.is_symlink() or any(parent.is_symlink() for parent in home.parents):
        raise ValueError('symlinked home directory')
    memories = home / 'memories'
    if memories.is_symlink():
        raise ValueError('memory directory is a symlink')
    if memories.exists():
        # rmdir is atomic and refuses nonempty directories; do not recursively
        # remove a potentially newer local state on an ephemeral restart.
        memories.rmdir()
    snapshots.restore_latest(home, key, store, catalog)


def run_guard(lease, prepare, make_backup, ready, stop, *, renew_interval=20,
              safe_window=75, backup_interval=600, tick=0.1) -> int:
    """Signal readiness only after restore; exit on uncertain lease renewal.

    The database lease is deliberately never released: s6 may need time to
    stop the gateway and WebUI after this process exits. Fencing remains
    necessary and an s6 finish handler must halt the entire container.
    A backup failure disables future backups until operator investigation;
    the guard keeps renewing while the unbacked local state remains at risk.
    """
    if not (0 < renew_interval < safe_window <= 90 and backup_interval > 0 and 0 < tick <= 1):
        raise ValueError('invalid guard timing')
    if stop.is_set():
        return 0
    before_acquire = timing._clock()
    lease.acquire()
    deadline = before_acquire + safe_window
    if timing._clock() >= deadline or stop.is_set():
        return 1
    init = timing._Task(prepare)
    heartbeat = None
    heartbeat_started = None
    work = None
    backup_disabled = False
    ready_sent = False
    next_renewal = before_acquire + renew_interval
    next_backup = None
    while True:
        now = timing._clock()
        if now >= deadline:
            print('Backup guard deadline exceeded.', file=sys.stderr, flush=True)
            return 1
        if heartbeat is not None and heartbeat.done.is_set():
            if heartbeat.error is not None:
                print(f'Backup guard renewal failed: {type(heartbeat.error).__name__}', file=sys.stderr, flush=True)
                return 1
            deadline = heartbeat_started + safe_window
            if now >= deadline:
                return 1
            next_renewal = heartbeat_started + renew_interval
            heartbeat = None
        if stop.is_set():
            return 0
        if heartbeat is None and now >= next_renewal:
            heartbeat_started = now
            heartbeat = timing._Task(lease.renew)
        if not ready_sent and init.done.is_set():
            if init.error is not None:
                print(f'Backup restore failed: {type(init.error).__name__}', file=sys.stderr, flush=True)
                return 1
            if heartbeat is not None and heartbeat.done.is_set() and heartbeat.error is not None:
                return 1
            if timing._clock() >= deadline:
                return 1
            ready()
            ready_sent = True
            next_backup = timing._clock() + backup_interval
        if ready_sent:
            if work is not None and work.done.is_set():
                if work.error is None:
                    print('Backup completed.', flush=True)
                else:
                    # A failed request may have committed remotely or left an
                    # orphan. Do not retry, prune, or manufacture more orphans
                    # without an operator checking the catalog and Storage.
                    # Continue renewing the lease: stopping the whole container
                    # immediately could discard the only unbacked local state.
                    backup_disabled = True
                    print(f'Backup failed: {type(work.error).__name__}. '
                          'Further backups disabled; operator investigation required.',
                          file=sys.stderr, flush=True)
                work = None
                next_backup = timing._clock() + backup_interval
            if not backup_disabled and work is None and timing._clock() >= next_backup:
                work = timing._Task(make_backup)
        stop.wait(tick)


def main() -> int:
    if os.environ.get('HERMES_S6_BACKUP_CANDIDATE') != '1':
        print('Candidate guard is disabled.', file=sys.stderr)
        return 1
    try:
        key = os.environ['HERMES_BACKUP_KEY'].encode('ascii')
        Fernet(key)
        store = backup.Storage(os.environ['SUPABASE_URL'], os.environ['SUPABASE_BUCKET'], os.environ['SUPABASE_SERVICE_ROLE_KEY'])
        catalog = snapshots.Catalog(store)
        lease = writer.WriterLease(store)
        home = Path('/opt/data')
        stop = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())

        def ready():
            os.write(3, b'\n')
            os.close(3)

        return run_guard(lease, lambda: restore_after_stage2(home, key, store, catalog, lease),
                         lambda: writer.rolling_backup(home, key, store, catalog, lease), ready, stop)
    except Exception as exc:
        print(f'Backup guard failed: {type(exc).__name__}', file=sys.stderr, flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
