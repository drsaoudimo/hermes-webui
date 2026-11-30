import threading

from scripts import render_s6_guard as guard
from tests.test_render_s6_guard import Lease, guard_opts


def test_failed_backup_is_not_automatically_retried_and_lease_keeps_renewing(capsys):
    lease = Lease()
    stop = threading.Event()
    backup_failed = threading.Event()
    attempts = []
    results = []

    def fail_backup():
        attempts.append(1)
        backup_failed.set()
        raise RuntimeError('secret error detail')

    thread = threading.Thread(target=lambda: results.append(guard.run_guard(
        lease, lambda: None, fail_backup, lambda: None, stop, **guard_opts())), daemon=True)
    thread.start()
    try:
        assert backup_failed.wait(1)
        # Several backup/renewal intervals elapse; no second upload is allowed.
        threading.Event().wait(0.15)
        assert attempts == [1]
        assert lease.renewed >= 2
    finally:
        stop.set()
        thread.join(1)
    assert not thread.is_alive()
    assert results == [0]
    assert lease.released == 0
    logs = capsys.readouterr().err
    assert 'Further backups disabled' in logs
    assert 'secret error detail' not in logs
