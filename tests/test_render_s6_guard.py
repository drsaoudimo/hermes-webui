import threading

import pytest

from scripts import render_s6_guard as guard
from tests.test_render_backup_supervisor import Lease, opts


class InitializedLease:
    def _check_store(self, store):
        pass

    def is_initialized(self):
        return True


def guard_opts():
    values = opts()
    values.pop('shutdown_grace')
    return values


def test_empty_catalog_never_removes_stage2_directory(tmp_path):
    class Empty:
        def count(self):
            return 0

    (tmp_path / 'memories').mkdir()
    with pytest.raises(RuntimeError, match='bootstrap'):
        guard.restore_after_stage2(tmp_path, b'key', object(), Empty(), InitializedLease())
    assert (tmp_path / 'memories').is_dir()


def test_restore_removes_only_empty_stage2_memories(tmp_path, monkeypatch):
    class Catalog:
        def count(self):
            return 1

    memories = tmp_path / 'memories'
    memories.mkdir()
    calls = []
    monkeypatch.setattr(guard.snapshots, 'restore_latest', lambda *args: calls.append(args))
    guard.restore_after_stage2(tmp_path, b'key', object(), Catalog(), InitializedLease())
    assert not memories.exists()
    assert len(calls) == 1


def test_populated_stage2_directory_not_removed(tmp_path):
    class Catalog:
        def count(self):
            return 1

    memories = tmp_path / 'memories'
    memories.mkdir()
    (memories / 'newer').write_text('do not delete')
    with pytest.raises(OSError):
        guard.restore_after_stage2(tmp_path, b'key', object(), Catalog(), InitializedLease())
    assert (memories / 'newer').read_text() == 'do not delete'


def test_failure_before_ready_never_signals_and_never_releases(capsys):
    lease = Lease()
    ready_calls = []

    def fail():
        raise RuntimeError('private error detail')

    result = guard.run_guard(lease, fail, lambda: None, lambda: ready_calls.append(1),
                             threading.Event(), **guard_opts())
    assert result == 1
    assert not ready_calls
    assert lease.released == 0
    assert 'private error detail' not in capsys.readouterr().err


def test_guard_restores_before_ready_and_stops_on_failed_renewal():
    def fail():
        raise RuntimeError('renew failed')

    lease = Lease(fail)
    events = []
    result = guard.run_guard(lease, lambda: events.append('restore'), lambda: events.append('backup'),
                             lambda: events.append('ready'), threading.Event(), **guard_opts())
    assert result == 1
    assert events == ['restore', 'ready']
    assert lease.released == 0


def test_guard_deadline_while_renewal_blocks():
    unblock = threading.Event()
    lease = Lease(lambda: unblock.wait(2))
    events = []
    try:
        result = guard.run_guard(lease, lambda: events.append('restore'), lambda: None,
                                 lambda: events.append('ready'), threading.Event(), **guard_opts())
        assert result == 1
        assert events == ['restore', 'ready']
        assert lease.released == 0
    finally:
        unblock.set()


def test_normal_shutdown_still_waits_for_lease_expiry():
    lease = Lease()
    stop = threading.Event()
    events = []

    def ready():
        events.append('ready')
        stop.set()

    result = guard.run_guard(lease, lambda: events.append('restore'), lambda: None, ready, stop, **guard_opts())
    assert result == 0
    assert events == ['restore', 'ready']
    assert lease.released == 0


def test_guard_runs_backups_without_overlapping_and_keeps_renewing():
    lease = Lease()
    stop = threading.Event()
    started = threading.Event()
    release = threading.Event()
    count = []
    result = []

    def backup():
        count.append(1)
        started.set()
        release.wait(2)

    thread = threading.Thread(target=lambda: result.append(guard.run_guard(
        lease, lambda: None, backup, lambda: None, stop, **guard_opts())), daemon=True)
    thread.start()
    try:
        assert started.wait(1)
        # Wait long enough for several renewal intervals and another backup interval.
        threading.Event().wait(0.13)
        assert len(count) == 1
        assert lease.renewed >= 2
    finally:
        stop.set()
        release.set()
        thread.join(1)
    assert not thread.is_alive()
    assert result == [0]
    assert lease.released == 0


def test_candidate_s6_wiring_gates_upstream_services():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / 'scripts/render-s6-candidate/s6-rc.d'
    guard_service = root / 'hermes-backup-guard'
    assert (guard_service / 'type').read_text().strip() == 'longrun'
    assert (guard_service / 'notification-fd').read_text().strip() == '3'
    assert (guard_service / 'dependencies.d/base').exists()
    assert (root / 'user/contents.d/hermes-backup-guard').exists()
    for service in ('main-hermes', 'dashboard', 'profile-gateways'):
        assert (root / service / 'dependencies.d/hermes-backup-guard').exists()
    finish = (guard_service / 'finish').read_text()
    assert '/run/s6/basedir/bin/halt' in finish
    assert 'exit 125' in finish


def test_uninitialized_marker_never_removes_local_state(tmp_path):
    class Uninitialized(InitializedLease):
        def is_initialized(self):
            return False

    class Catalog:
        def count(self):
            pytest.fail('must not read catalog on uninitialized marker')

    (tmp_path / 'memories').mkdir()
    with pytest.raises(RuntimeError, match='not been initialized'):
        guard.restore_after_stage2(tmp_path, b'key', object(), Catalog(), Uninitialized())
    assert (tmp_path / 'memories').exists()
