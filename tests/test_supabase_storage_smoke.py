import io
import json

import pytest

from scripts import supabase_storage_smoke as smoke
from scripts.render_state_backup import Storage


class MemoryStore:
    def __init__(self, bucket="disposable-test"):
        self.url = f"https://project.supabase.co/storage/v1/object/{bucket}/hermes-snapshot.fernet"
        self.secret = "test-only"
        self.objects = {}

    def request(self, method, data=None, *, object_name, upsert=True):
        if method == "POST":
            assert not upsert and object_name not in self.objects
            self.objects[object_name] = data
            return b""
        return self.objects[object_name]


def test_synthetic_round_trip_and_cleanup(monkeypatch):
    store = MemoryStore()
    removed = []

    def delete(store, name):
        removed.append(name)
        del store.objects[name]

    monkeypatch.setattr(smoke, "delete_test_object", delete)
    smoke.run_smoke(store)
    assert len(removed) == 1
    assert not store.objects


def test_test_bucket_is_mandatory():
    store = MemoryStore("hermes-backups")
    with pytest.raises(ValueError, match="disposable"):
        smoke.run_smoke(store)
    assert not store.objects


def test_cleanup_after_corrupted_download(monkeypatch):
    store = MemoryStore()
    real_request = store.request

    def request(method, *args, **kwargs):
        if method == "GET":
            return b"corrupt"
        return real_request(method, *args, **kwargs)

    store.request = request
    monkeypatch.setattr(smoke, "delete_test_object", lambda s, name: s.objects.pop(name))
    with pytest.raises(ValueError, match="differs"):
        smoke.run_smoke(store)
    assert not store.objects


def test_storage_delete_targets_only_exact_test_object(monkeypatch):
    calls = []
    name = "snapshots/" + "a" * 32 + ".fernet"

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    class Opener:
        def open(self, request, timeout):
            calls.append(request)
            return Response(json.dumps([{"name": name}]).encode())

    monkeypatch.setattr(smoke.urllib.request, "build_opener", lambda *_: Opener())
    store = Storage("https://project.supabase.co", "disposable-test", "secret")
    smoke.delete_test_object(store, name)
    assert calls[0].method == "DELETE"
    assert calls[0].full_url.endswith("/object/disposable-test")
    assert json.loads(calls[0].data) == {"prefixes": [name]}
    with pytest.raises(ValueError):
        smoke.delete_test_object(store, "../../other")
    with pytest.raises(ValueError, match="disposable"):
        smoke.delete_test_object(Storage("https://project.supabase.co", "hermes-backups", "secret"), name)
    assert len(calls) == 1
