import os
import sys
import threading
import time

from scripts.render_backup_supervisor import supervise


class Lease:
    def __init__(self, renew_fn=None):
        self.renew_fn = renew_fn or (lambda: None)
        self.acquired = 0
        self.renewed = 0
        self.released = 0

    def acquire(self):
        self.acquired += 1

    def renew(self):
        self.renewed += 1
        self.renew_fn()

    def release(self):
        self.released += 1


def opts():
    return {'renew_interval': 0.03, 'safe_window': 0.2, 'backup_interval': 0.04,
            'tick': 0.005, 'shutdown_grace': 0}


def test_restore_failure_never_starts_service(tmp_path):
    marker = tmp_path / 'started'
    code = f"from pathlib import Path; Path({str(marker)!r}).touch()"
    lease = Lease()

    def fail():
        raise RuntimeError('restore failed with secret')

    assert supervise(lease, fail, lambda: None, [sys.executable, '-c', code], threading.Event(), **opts()) == 1
    assert not marker.exists()
    assert lease.released == 1


def test_successful_restore_then_backup_and_normal_shutdown(tmp_path):
    marker = tmp_path / 'started'
    code = f"from pathlib import Path; import time; Path({str(marker)!r}).touch(); time.sleep(10)"
    stop = threading.Event()
    lease = Lease()
    events = []

    def backup():
        assert marker.exists()
        events.append('backup')
        stop.set()

    assert supervise(lease, lambda: events.append('restore'), backup,
                     [sys.executable, '-c', code], stop, **opts()) == 0
    assert events == ['restore', 'backup']
    assert lease.renewed > 0
    assert lease.released == 1


def test_renewal_failure_stops_real_child_and_does_not_release(tmp_path, capsys):
    marker = tmp_path / 'pid'
    code = f"from pathlib import Path; import os,time; Path({str(marker)!r}).write_text(str(os.getpid())); time.sleep(10)"

    def fail():
        raise RuntimeError('sensitive provider detail')

    lease = Lease(fail)
    result = supervise(lease, lambda: None, lambda: None, [sys.executable, '-c', code], threading.Event(), **opts())
    assert result == 1
    assert marker.exists()
    pid = int(marker.read_text())
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pass
    else:
        raise AssertionError('child still running')
    assert lease.released == 0
    assert 'sensitive provider detail' not in capsys.readouterr().err


def test_blocked_renewal_stops_at_local_deadline_and_does_not_release(tmp_path):
    entered = threading.Event()
    unblock = threading.Event()
    lease = Lease(lambda: (entered.set(), unblock.wait(2)))
    marker = tmp_path / 'started'
    code = f"from pathlib import Path; import time; Path({str(marker)!r}).touch(); time.sleep(10)"
    start = time.monotonic()
    try:
        result = supervise(lease, lambda: None, lambda: None, [sys.executable, '-c', code], threading.Event(), **opts())
        assert result == 1
        assert entered.is_set() and marker.exists()
        assert time.monotonic() - start < 1
        assert lease.released == 0
    finally:
        unblock.set()


def test_hanging_restore_never_starts_child_and_never_releases_early(tmp_path):
    release_prepare = threading.Event()
    stop = threading.Event()
    lease = Lease(lambda: (_ for _ in ()).throw(RuntimeError('network')))
    marker = tmp_path / 'started'
    code = f"from pathlib import Path; Path({str(marker)!r}).touch()"
    try:
        result = supervise(lease, lambda: release_prepare.wait(2), lambda: None,
                           [sys.executable, '-c', code], stop, **opts())
        assert result == 1
        assert not marker.exists()
        assert lease.released == 0
    finally:
        release_prepare.set()


def test_backup_blocked_does_not_prevent_stopping_on_lease_failure(tmp_path):
    release_backup = threading.Event()
    started_backup = threading.Event()
    marker = tmp_path / 'started'
    code = f"from pathlib import Path; import time; Path({str(marker)!r}).touch(); time.sleep(10)"

    def fail_after_backup_starts():
        if started_backup.is_set():
            raise RuntimeError('renewal failed')

    def backup():
        started_backup.set()
        release_backup.wait(2)

    lease = Lease(fail_after_backup_starts)
    try:
        assert supervise(lease, lambda: None, backup, [sys.executable, '-c', code],
                         threading.Event(), **opts()) == 1
        assert started_backup.is_set() and marker.exists()
        assert lease.released == 0
    finally:
        release_backup.set()


def test_initializer_base_exception_is_failure(tmp_path):
    marker = tmp_path / 'started'
    code = f"from pathlib import Path; Path({str(marker)!r}).touch()"

    def abort():
        raise SystemExit(1)

    assert supervise(Lease(), abort, lambda: None, [sys.executable, '-c', code],
                     threading.Event(), **opts()) == 1
    assert not marker.exists()


def test_restore_run_and_rolling_backup_end_to_end_with_synthetic_state(tmp_path):
    from cryptography.fernet import Fernet

    from scripts import supabase_snapshot_catalog as snapshots
    from scripts.supabase_writer_lease import rolling_backup
    from tests.test_supabase_snapshot_catalog import MemoryCatalog, MemoryStore

    source = tmp_path / 'original'
    (source / 'memories').mkdir(parents=True)
    (source / 'memories' / 'MEMORY.md').write_text('initial synthetic state')
    key = Fernet.generate_key()
    catalog, store = MemoryCatalog(), MemoryStore()
    snapshots.upload_version(source, key, store, catalog)
    home = tmp_path / 'restored'
    marker = tmp_path / 'ready'
    code = (f"from pathlib import Path; import time; p=Path({str(home)!r})/'memories'/'MEMORY.md'; "
            f"assert p.read_text() == 'initial synthetic state'; p.write_text('updated synthetic state'); "
            f"Path({str(marker)!r}).touch(); time.sleep(10)")
    stop = threading.Event()
    finished = threading.Event()

    class FakeFencedLease(Lease):
        def _check_store(self, store):
            pass

        def _credentials(self):
            return {'p_generation': 1}

        def publish(self, row, *, max_versions):
            assert len(catalog.rows) < max_versions
            catalog.record(row)

        def prune_oldest(self, *, retain):
            assert len(catalog.rows) <= retain
            return None

    lease = FakeFencedLease()

    def backup():
        if marker.exists():
            rolling_backup(home, key, store, catalog, lease, retain=2)
            finished.set()

    def request_stop():
        if finished.wait(2):
            time.sleep(0.02)
            stop.set()

    stopper = threading.Thread(target=request_stop, daemon=True)
    stopper.start()
    assert supervise(lease, lambda: snapshots.restore_latest(home, key, store, catalog), backup,
                     [sys.executable, '-c', code], stop, **opts()) == 0
    assert finished.is_set()
    check = tmp_path / 'check'
    snapshots.restore_latest(check, key, store, catalog)
    assert (check / 'memories' / 'MEMORY.md').read_text() == 'updated synthetic state'
