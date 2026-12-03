import io
import json

import pytest
from cryptography.fernet import Fernet

from scripts import supabase_snapshot_catalog as snapshots
from scripts.render_state_backup import Storage


class MemoryStore:
    def __init__(self):
        self.objects = {}
        self.url = 'https://project.supabase.co/storage/v1/object/private/hermes-snapshot.fernet'

    def request(self, method, data=None, *, object_name, upsert=True):
        if method == "POST":
            assert not upsert
            assert object_name not in self.objects
            self.objects[object_name] = data
            return b""
        return self.objects[object_name]


class MemoryCatalog:
    def __init__(self):
        self.rows = []
        self.fail = False

    def record(self, row):
        if self.fail:
            raise RuntimeError("unavailable")
        self.rows.append(row)

    def count(self):
        return len(self.rows)

    def latest(self):
        if not self.rows:
            raise ValueError("no snapshot")
        return self.rows[-1]


def test_versions_restore_latest_and_keep_previous(tmp_path):
    home = tmp_path / "home"
    (home / "memories").mkdir(parents=True)
    mem = home / "memories" / "MEMORY.md"
    mem.write_text("first")
    key = Fernet.generate_key()
    store, catalog = MemoryStore(), MemoryCatalog()
    first = snapshots.upload_version(home, key, store, catalog)
    mem.write_text("second")
    second = snapshots.upload_version(home, key, store, catalog)
    assert first != second
    assert len(store.objects) == len(catalog.rows) == 2
    target = tmp_path / "restore"
    assert snapshots.restore_latest(target, key, store, catalog) == 1
    assert (target / "memories" / "MEMORY.md").read_text() == "second"


def test_version_cap_preserves_previous_snapshots_and_fails_closed(tmp_path):
    home = tmp_path / "home"
    (home / "memories").mkdir(parents=True)
    (home / "memories" / "x").write_text("safe")
    store, catalog = MemoryStore(), MemoryCatalog()
    key = Fernet.generate_key()
    snapshots.upload_version(home, key, store, catalog, max_versions=2)
    snapshots.upload_version(home, key, store, catalog, max_versions=2)
    saved = dict(store.objects)
    with pytest.raises(RuntimeError, match="limit reached"):
        snapshots.upload_version(home, key, store, catalog, max_versions=2)
    assert store.objects == saved
    assert len(catalog.rows) == 2
    assert snapshots.restore_latest(tmp_path / "restore", key, store, catalog) == 1
    with pytest.raises(ValueError, match="max_versions"):
        snapshots.upload_version(home, key, store, catalog, max_versions=1)


def test_count_failure_does_not_upload(tmp_path):
    store, catalog = MemoryStore(), MemoryCatalog()

    def fail_count():
        raise RuntimeError("count unavailable")

    catalog.count = fail_count
    with pytest.raises(RuntimeError, match="count unavailable"):
        snapshots.upload_version(tmp_path, Fernet.generate_key(), store, catalog)
    assert not store.objects and not catalog.rows


def test_failed_metadata_write_keeps_previous_version(tmp_path):
    home = tmp_path / "home"
    (home / "memories").mkdir(parents=True)
    memory = home / "memories" / "MEMORY.md"
    memory.write_text("safe")
    store, catalog = MemoryStore(), MemoryCatalog()
    key = Fernet.generate_key()
    snapshots.upload_version(home, key, store, catalog)
    memory.write_text("new")
    catalog.fail = True
    with pytest.raises(RuntimeError):
        snapshots.upload_version(home, key, store, catalog)
    assert len(store.objects) == 2  # unindexed object is left alone
    target = tmp_path / "restore"
    snapshots.restore_latest(target, key, store, catalog)
    assert (target / "memories" / "MEMORY.md").read_text() == "safe"


def test_failed_upload_does_not_publish_metadata(tmp_path):
    home = tmp_path / "home"
    (home / "memories").mkdir(parents=True)
    (home / "memories" / "x").write_text("safe")

    class FailedStore:
        def request(self, *args, **kwargs):
            raise RuntimeError("storage unavailable")

    catalog = MemoryCatalog()
    with pytest.raises(RuntimeError):
        snapshots.upload_version(home, Fernet.generate_key(), FailedStore(), catalog)
    assert not catalog.rows


def test_corrupted_data_and_invalid_catalog_fail_before_restore(tmp_path):
    home = tmp_path / "home"
    (home / "memories").mkdir(parents=True)
    (home / "memories" / "x").write_text("safe")
    key = Fernet.generate_key()
    store, catalog = MemoryStore(), MemoryCatalog()
    ident = snapshots.upload_version(home, key, store, catalog)
    store.objects[f"snapshots/{ident}.fernet"] = b"corrupt"
    target = tmp_path / "restored"
    with pytest.raises(ValueError):
        snapshots.restore_latest(target, key, store, catalog)
    assert not target.exists()
    catalog.rows[-1]["snapshot_id"] = "../../oops"
    with pytest.raises(ValueError):
        snapshots.restore_latest(target, key, store, catalog)
    assert not target.exists()


def test_catalog_http_query_and_private_metadata(monkeypatch):
    calls = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    class Opener:
        def open(self, request, timeout):
            calls.append(request)
            return Response(b'[{"snapshot_id":"' + b'a' * 32 + b'","size_bytes":1,"sha256":"' + b'b' * 64 + b'"}]' if request.method == "GET" else b"")

    monkeypatch.setattr(snapshots.urllib.request, "build_opener", lambda *_: Opener())
    catalog = snapshots.Catalog(Storage("https://project.supabase.co", "private", "secret"))
    row = {"snapshot_id": "a" * 32, "size_bytes": 1, "sha256": "b" * 64}
    catalog.record(row)
    assert json.loads(calls[0].data) == row
    assert catalog.latest() == row
    assert calls[1].full_url.startswith("https://project.supabase.co/rest/v1/hermes_snapshot_catalog?")
    assert calls[1].get_header("Authorization") == "Bearer secret"


@pytest.mark.parametrize(("header", "expected"), [("0-0/3", 3), ("*/0", 0)])
def test_catalog_exact_count(monkeypatch, header, expected):
    calls = []

    class Response(io.BytesIO):
        headers = {"Content-Range": header}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    class Opener:
        def open(self, request, timeout):
            calls.append(request)
            return Response()

    monkeypatch.setattr(snapshots.urllib.request, "build_opener", lambda *_: Opener())
    catalog = snapshots.Catalog(Storage("https://project.supabase.co", "private", "secret"))
    assert catalog.count() == expected
    assert calls[0].method == "HEAD"
    assert calls[0].get_header("Prefer") == "count=exact"


def test_catalog_count_requires_exact_header(monkeypatch):
    class Response(io.BytesIO):
        headers = {"Content-Range": "0-0/*"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    class Opener:
        def open(self, request, timeout):
            return Response()

    monkeypatch.setattr(snapshots.urllib.request, "build_opener", lambda *_: Opener())
    catalog = snapshots.Catalog(Storage("https://project.supabase.co", "private", "secret"))
    with pytest.raises(ValueError, match="exact"):
        catalog.count()


def test_storage_does_not_allow_arbitrary_paths():
    store = Storage("https://project.supabase.co", "private", "secret")
    with pytest.raises(ValueError):
        store.request("GET", object_name="../../wrong")
