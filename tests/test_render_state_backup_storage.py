import io
import urllib.error

import pytest

from scripts import render_state_backup as backup


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_private_storage_endpoints_and_auth(monkeypatch):
    requests = []

    class Opener:
        def open(self, request, timeout):
            requests.append((request, timeout))
            return Response(b"ok")

    monkeypatch.setattr(backup.urllib.request, "build_opener", lambda *_: Opener())
    store = backup.Storage("https://project.supabase.co", "hermes-backups", "private-key")
    assert store.request("POST", b"encrypted") == b"ok"
    assert store.request("GET") == b"ok"
    upload, download = requests[0][0], requests[1][0]
    assert upload.full_url.endswith("/object/hermes-backups/hermes-snapshot.fernet")
    assert upload.get_header("X-upsert") == "true"
    assert upload.data == b"encrypted"
    assert download.full_url.endswith("/object/authenticated/hermes-backups/hermes-snapshot.fernet")
    assert download.get_header("Authorization") == "Bearer private-key"


def test_missing_remote_is_failure_not_empty_snapshot(monkeypatch):
    class Opener:
        def open(self, request, timeout):
            raise urllib.error.HTTPError(request.full_url, 404, "missing", {}, None)

    monkeypatch.setattr(backup.urllib.request, "build_opener", lambda *_: Opener())
    store = backup.Storage("https://project.supabase.co", "private", "private-key")
    with pytest.raises(RuntimeError, match="HTTP 404"):
        store.request("GET")
