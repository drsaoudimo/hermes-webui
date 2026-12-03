import io
import sqlite3
import tarfile

import pytest
from cryptography.fernet import Fernet, InvalidToken

from scripts import render_state_backup as backup


def test_round_trip_wal_and_excludes_secrets(tmp_path):
    home = tmp_path / "source"
    home.mkdir()
    db = sqlite3.connect(home / "state.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE messages (body TEXT)")
    db.execute("INSERT INTO messages VALUES ('hello')")
    db.commit()
    (home / "memories").mkdir()
    (home / "memories" / "MEMORY.md").write_text("remember me")
    (home / "webui" / "sessions").mkdir(parents=True)
    (home / "webui" / "sessions" / "a.json").write_text('{"title":"hello"}')
    (home / ".env").write_text("SECRET=do-not-back-up")
    (home / "config.yaml").write_text("api_key: do-not-back-up")
    key = Fernet.generate_key()
    snapshot = backup.make_snapshot(home, key)
    assert b"remember me" not in snapshot
    restored = tmp_path / "restored"
    assert backup.restore_snapshot(restored, key, snapshot) == 3
    assert (restored / "memories" / "MEMORY.md").read_text() == "remember me"
    assert not (restored / ".env").exists()
    assert not (restored / "config.yaml").exists()
    with sqlite3.connect(restored / "state.db") as check:
        assert check.execute("SELECT body FROM messages").fetchone() == ("hello",)
    db.close()


def test_restore_rejects_wrong_key_and_existing_data(tmp_path):
    src = tmp_path / "src"
    (src / "memories").mkdir(parents=True)
    (src / "memories" / "USER.md").write_text("original")
    key = Fernet.generate_key()
    blob = backup.make_snapshot(src, key)
    with pytest.raises(InvalidToken):
        backup.restore_snapshot(tmp_path / "out", Fernet.generate_key(), blob)
    with pytest.raises(ValueError):
        backup.restore_snapshot(src, key, blob)
    assert (src / "memories" / "USER.md").read_text() == "original"


def test_restore_rolls_back_published_roots_on_rename_failure(tmp_path, monkeypatch):
    src = tmp_path / "src"
    (src / "memories").mkdir(parents=True)
    (src / "memories" / "MEMORY.md").write_text("important")
    (src / "webui" / "sessions").mkdir(parents=True)
    (src / "webui" / "sessions" / "a.json").write_text("session")
    key = Fernet.generate_key()
    blob = backup.make_snapshot(src, key)
    dest = tmp_path / "dest"
    (dest / "webui").mkdir(parents=True)
    (dest / "webui" / "settings.json").write_text("keep")
    original_rename = backup.os.rename
    calls = 0

    def fail_second_rename(source, target):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated publish failure")
        return original_rename(source, target)

    monkeypatch.setattr(backup.os, "rename", fail_second_rename)
    with pytest.raises(OSError, match="simulated"):
        backup.restore_snapshot(dest, key, blob)
    assert not (dest / "memories").exists()
    assert not (dest / "webui" / "sessions").exists()
    assert (dest / "webui" / "settings.json").read_text() == "keep"
    assert not list(dest.glob(".snapshot-restore-*"))


def test_restore_reports_failed_rollback(tmp_path, monkeypatch):
    src = tmp_path / "src"
    (src / "memories").mkdir(parents=True)
    (src / "memories" / "x").write_text("saved")
    (src / "webui" / "sessions").mkdir(parents=True)
    (src / "webui" / "sessions" / "a.json").write_text("session")
    key = Fernet.generate_key()
    blob = backup.make_snapshot(src, key)
    dest = tmp_path / "dest"
    original_rename = backup.os.rename
    calls = 0

    def fail_publish_and_rollback(source, target):
        nonlocal calls
        calls += 1
        if calls >= 2:
            raise OSError("simulated failure")
        return original_rename(source, target)

    monkeypatch.setattr(backup.os, "rename", fail_publish_and_rollback)
    with pytest.raises(RuntimeError, match="rollback failed"):
        backup.restore_snapshot(dest, key, blob)
    assert (dest / "memories" / "x").read_text() == "saved"
    assert not (dest / "webui" / "sessions").exists()


def test_restore_rejects_symlinked_destination_parent(tmp_path):
    src = tmp_path / "src"
    (src / "memories").mkdir(parents=True)
    (src / "memories" / "x").write_text("test")
    key = Fernet.generate_key()
    blob = backup.make_snapshot(src, key)
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "webui").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="symlinked"):
        backup.restore_snapshot(dest, key, blob)
    assert not (dest / "memories").exists()


def test_rejects_symlink_and_empty_snapshot(tmp_path):
    with pytest.raises(ValueError):
        backup.make_snapshot(tmp_path, Fernet.generate_key())
    (tmp_path / "webui").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError):
        backup.make_snapshot(tmp_path, Fernet.generate_key())


def test_rejects_traversal_and_links_before_writing(tmp_path):
    key = Fernet.generate_key()
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        entry = tarfile.TarInfo("memories/../../stolen")
        entry.size = 3
        archive.addfile(entry, io.BytesIO(b"bad"))
    with pytest.raises(ValueError):
        backup.restore_snapshot(tmp_path / "out", key, Fernet(key).encrypt(data.getvalue()))
    assert not (tmp_path / "out").exists()


def test_file_changed_during_snapshot_is_rejected(tmp_path, monkeypatch):
    (tmp_path / "memories").mkdir()
    target = tmp_path / "memories" / "x"
    target.write_text("before")
    original = backup.os.fstat
    calls = 0

    def mutate_after_first_stat(fd):
        nonlocal calls
        result = original(fd)
        calls += 1
        if calls == 1:
            target.write_text("changed during read")
        return result

    monkeypatch.setattr(backup.os, "fstat", mutate_after_first_stat)
    with pytest.raises(ValueError, match="changed"):
        backup.make_snapshot(tmp_path, Fernet.generate_key())


def test_size_limit_and_url_validation(tmp_path, monkeypatch):
    (tmp_path / "memories").mkdir()
    (tmp_path / "memories" / "x").write_bytes(b"12345")
    monkeypatch.setattr(backup, "MAX_RAW", 4)
    with pytest.raises(ValueError):
        backup.make_snapshot(tmp_path, Fernet.generate_key())
    with pytest.raises(ValueError):
        backup.Storage("http://example.com", "private", "secret")
    with pytest.raises(ValueError):
        backup.Storage("https://fake.supabase.co.evil.test", "private", "secret")
    assert backup.Storage("https://abc.supabase.co", "private", "secret").url.endswith("/private/hermes-snapshot.fernet")
