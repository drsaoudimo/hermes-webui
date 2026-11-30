#!/usr/bin/env python3
"""Experimental supervisor building block; NOT wired into the Render image.

The caller must supply a fenced lease, restore-only initializer and fenced
backup callback. Do not use with valuable data until process-tree, overlap and
real service integration tests have passed. Not a distributed consensus system.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence


class _Task:
    def __init__(self, fn: Callable[[], object]):
        self.done = threading.Event()
        self.error: BaseException | None = None

        def run():
            try:
                fn()
            except BaseException as exc:
                self.error = exc
            finally:
                self.done.set()

        threading.Thread(target=run, daemon=True).start()


def _clock() -> float:
    # Linux CLOCK_BOOTTIME includes host suspend, unlike CLOCK_MONOTONIC.
    if hasattr(time, 'CLOCK_BOOTTIME'):
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.monotonic()


def _stop_group(child: subprocess.Popen, grace: float) -> None:
    """Stop the child process group even if its immediate leader exited."""
    try:
        os.killpg(child.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    # The group can outlive its leader. Do not release the lease immediately
    # upon leader exit: allow a bounded grace period then kill the group.
    time.sleep(grace)
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        child.wait(timeout=2)
    except subprocess.TimeoutExpired:
        raise RuntimeError('child process did not stop') from None


def supervise(lease, prepare: Callable[[], object], make_backup: Callable[[], object],
              command: Sequence[str], stop: threading.Event, *, env: dict[str, str] | None = None,
              renew_interval: float = 20, safe_window: float = 75, backup_interval: float = 600,
              tick: float = 0.1, shutdown_grace: float = 2) -> int:
    """Run an isolated child only while conservatively timed lease is healthy.

    A 120-second DB TTL is assumed. The safe local window is measured from
    *before* each request, not response time. Callbacks run in daemon threads so
    the deadline can still be enforced while network or backup operations block.
    On any uncertain renewal, the child is stopped and the lease is not released
    early. This cannot guarantee that a paused/frozen machine stops its child
    before expiry; fencing at catalog publish remains mandatory.
    """
    if not command:
        raise ValueError('child command is required')
    if not (0 < renew_interval < safe_window <= 90 and backup_interval > 0 and 0 < tick <= 1 and shutdown_grace >= 0):
        raise ValueError('invalid supervisor timing')
    if stop.is_set():
        return 0

    started = _clock()
    lease.acquire()
    deadline = started + safe_window
    acquired = True
    child = None
    healthy = True
    initialization = None
    heartbeat = None
    backup = None
    try:
        if _clock() >= deadline or stop.is_set():
            healthy = False
            return 1
        initialization = _Task(prepare)
        next_renewal = started + renew_interval
        next_backup = None
        heartbeat_started = None
        while True:
            now = _clock()
            # Check expiry before accepting even a successful late renewal.
            if now >= deadline:
                healthy = False
                print('Backup lease safety deadline exceeded; stopping service.', file=sys.stderr, flush=True)
                return 1
            if heartbeat is not None and heartbeat.done.is_set():
                if heartbeat.error is not None:
                    healthy = False
                    print(f'Backup lease renewal failed: {type(heartbeat.error).__name__}; stopping service.', file=sys.stderr, flush=True)
                    return 1
                deadline = heartbeat_started + safe_window
                if now >= deadline:
                    healthy = False
                    return 1
                next_renewal = heartbeat_started + renew_interval
                heartbeat = None
            if stop.is_set():
                return 0
            if heartbeat is None and now >= next_renewal:
                heartbeat_started = now
                heartbeat = _Task(lease.renew)
            if initialization is not None and initialization.done.is_set():
                if initialization.error is not None:
                    print(f'Backup restore failed: {type(initialization.error).__name__}; refusing to start.', file=sys.stderr, flush=True)
                    return 1
                initialization = None
                # A renewal may have failed since the top of the loop. Avoid
                # starting when a completed failing request has not been read.
                if heartbeat is not None and heartbeat.done.is_set() and heartbeat.error is not None:
                    healthy = False
                    return 1
                child = subprocess.Popen(list(command), env=env, start_new_session=True)
                next_backup = _clock() + backup_interval
            if child is not None:
                if child.poll() is not None:
                    print('Service process exited; stopping supervisor.', file=sys.stderr, flush=True)
                    return 1
                if backup is not None and backup.done.is_set():
                    if backup.error is not None:
                        print(f'Backup failed: {type(backup.error).__name__}', file=sys.stderr, flush=True)
                    else:
                        print('Backup completed.', flush=True)
                    backup = None
                    next_backup = _clock() + backup_interval
                if backup is None and _clock() >= next_backup:
                    backup = _Task(make_backup)
            stop.wait(tick)
    finally:
        stopped = True
        if child is not None:
            try:
                _stop_group(child, shutdown_grace)
            except (OSError, RuntimeError):
                stopped = False
                print('Failed to stop service process group.', file=sys.stderr, flush=True)
        # Never release while a restore, backup or heartbeat may still be
        # running, after lease uncertainty, or before the child has stopped.
        in_flight = any(task is not None and not task.done.is_set() for task in (initialization, heartbeat, backup))
        if acquired and healthy and stopped and not in_flight:
            try:
                lease.release()
            except Exception as exc:
                print(f'Backup lease release failed: {type(exc).__name__}', file=sys.stderr, flush=True)
        if not stopped:
            raise RuntimeError('service process group could not be stopped') from None
