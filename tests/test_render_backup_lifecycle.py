import pytest
from cryptography.fernet import Fernet

from scripts import render_backup_lifecycle as lifecycle


class Guard:
    def __init__(self):
        self.valid = True

    def check(self):
        if not self.valid:
            raise RuntimeError("lease lost")


class Catalog:
    def __init__(self, count):
        self.value = count

    def count(self):
        return self.value


def build(tmp_path, count=0):
    guard = Guard()
    return lifecycle.BackupLifecycle(tmp_path / "home", Fernet.generate_key(), object(), Catalog(count), guard), guard


def test_empty_requires_explicit_bootstrap(tmp_path):
    coordinator, _ = build(tmp_path)
    with pytest.raises(RuntimeError, match="explicit bootstrap"):
        coordinator.prepare()
    with pytest.raises(RuntimeError, match="must succeed"):
        coordinator.backup_once()
    assert coordinator.prepare(allow_empty_bootstrap=True) == "bootstrap"


def test_bootstrap_refuses_existing_state(tmp_path):
    coordinator, _ = build(tmp_path)
    coordinator.home.mkdir()
    (coordinator.home / "state.db").write_text("local state")
    with pytest.raises(RuntimeError, match="empty state"):
        coordinator.prepare(allow_empty_bootstrap=True)
    assert (coordinator.home / "state.db").read_text() == "local state"


def test_failed_restore_or_count_never_enables_backup(tmp_path, monkeypatch):
    coordinator, _ = build(tmp_path, count=1)
    monkeypatch.setattr(lifecycle.snapshots, "restore_latest", lambda *_: (_ for _ in ()).throw(RuntimeError("broken")))
    with pytest.raises(RuntimeError, match="broken"):
        coordinator.prepare(allow_empty_bootstrap=True)
    with pytest.raises(RuntimeError, match="must succeed"):
        coordinator.backup_once()
    coordinator.catalog.count = lambda: (_ for _ in ()).throw(RuntimeError("unavailable"))
    with pytest.raises(RuntimeError, match="unavailable"):
        coordinator.prepare(allow_empty_bootstrap=True)
    with pytest.raises(RuntimeError, match="must succeed"):
        coordinator.backup_once()


def test_restore_happens_before_backup_and_lease_loss_stops_upload(tmp_path, monkeypatch):
    coordinator, guard = build(tmp_path, count=1)
    calls = []
    monkeypatch.setattr(lifecycle.snapshots, "restore_latest", lambda *_: calls.append("restore"))
    monkeypatch.setattr(lifecycle.snapshots, "upload_version", lambda *_, **__: calls.append("upload") or "id")
    assert coordinator.prepare() == "restored"
    assert coordinator.backup_once() == "id"
    assert calls == ["restore", "upload"]
    guard.valid = False
    with pytest.raises(RuntimeError, match="lease lost"):
        coordinator.backup_once()
    assert calls == ["restore", "upload"]


def test_ten_minute_wait_and_retry_without_logging_error_details(tmp_path, monkeypatch, capsys):
    coordinator, _ = build(tmp_path)
    coordinator.prepare(allow_empty_bootstrap=True)
    attempts = []

    def upload(*args, **kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("secret should not be printed")
        return "synthetic-id"

    monkeypatch.setattr(lifecycle.snapshots, "upload_version", upload)

    class Stop:
        def __init__(self):
            self.waits = []

        def wait(self, seconds):
            self.waits.append(seconds)
            return len(self.waits) == 3

    stop = Stop()
    coordinator.run_until_stopped(stop)
    output = capsys.readouterr()
    assert stop.waits == [600, 600, 600]
    assert len(attempts) == 2
    assert "secret should not be printed" not in output.err + output.out
    assert "Snapshot failed: RuntimeError" in output.err
