import getpass
import io
import json
import warnings

import pytest

from scripts import supabase_catalog_smoke_interactive as smoke
from scripts.render_state_backup import Storage
from tests.test_supabase_snapshot_catalog import MemoryStore


class Store(MemoryStore):
    def __init__(self):
        super().__init__()
        self.url = 'https://project.supabase.co/storage/v1/object/hermes-backups-test/hermes-snapshot.fernet'
        self.secret = 'dummy'


class Catalog:
    def __init__(self, store):
        self.rows = []
        self.fail_record = False

    def count(self):
        return len(self.rows)

    def record(self, row):
        if self.fail_record:
            raise RuntimeError('ambiguous insert')
        self.rows.append(row)

    def latest(self):
        return self.rows[-1]

    def remove_confirmed(self, snapshot_id):
        assert self.rows[-1]['snapshot_id'] == snapshot_id
        self.rows.pop()


def test_synthetic_roundtrip_and_cleanup(monkeypatch):
    store = Store()
    catalog = Catalog(store)
    monkeypatch.setattr(smoke, 'TestCatalog', lambda _: catalog)
    deleted = []

    def delete(store, name):
        deleted.append(name)
        del store.objects[name]

    monkeypatch.setattr(smoke.storage_smoke, 'delete_test_object', delete)
    smoke.run_smoke(store)
    assert len(deleted) == 1
    assert not store.objects and not catalog.rows


def test_non_test_bucket_rejected_before_catalog(monkeypatch):
    store = Store()
    store.url = store.url.replace('hermes-backups-test', 'hermes-backups')
    monkeypatch.setattr(smoke, 'TestCatalog', lambda _: pytest.fail('must not access catalog'))
    with pytest.raises(ValueError, match='test bucket'):
        smoke.run_smoke(store)


def test_ambiguous_insert_preserves_object(monkeypatch):
    store = Store()
    catalog = Catalog(store)
    catalog.fail_record = True
    monkeypatch.setattr(smoke, 'TestCatalog', lambda _: catalog)
    monkeypatch.setattr(smoke.storage_smoke, 'delete_test_object', lambda *_: pytest.fail('must not delete'))
    with pytest.raises(RuntimeError, match='ambiguous'):
        smoke.run_smoke(store)
    assert len(store.objects) == 1


def test_failed_row_delete_never_deletes_object(monkeypatch):
    store = Store()
    catalog = Catalog(store)
    monkeypatch.setattr(smoke, 'TestCatalog', lambda _: catalog)
    monkeypatch.setattr(catalog, 'remove_confirmed', lambda _: (_ for _ in ()).throw(RuntimeError('timeout')))
    monkeypatch.setattr(smoke.storage_smoke, 'delete_test_object', lambda *_: pytest.fail('must not delete'))
    with pytest.raises(RuntimeError, match='timeout'):
        smoke.run_smoke(store)
    assert len(store.objects) == 1


def test_test_table_delete_exact_row(monkeypatch):
    requests = []
    ident = 'a' * 32

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    class Opener:
        def open(self, request, timeout):
            requests.append(request)
            return Response(json.dumps([{'snapshot_id': ident}]).encode())

    monkeypatch.setattr('urllib.request.build_opener', lambda *_: Opener())
    catalog = smoke.TestCatalog(Storage('https://project.supabase.co', 'hermes-backups-test', 'dummy'))
    catalog.remove_confirmed(ident)
    assert '/rest/v1/hermes_snapshot_catalog_smoke_test?' in requests[0].full_url
    assert 'snapshot_id=eq.' + ident in requests[0].full_url
    assert requests[0].method == 'DELETE'


def test_interactive_abort_without_echo(monkeypatch, capsys):
    answers = iter(['https://project.supabase.co', 'hermes-backups-test'])
    monkeypatch.setattr('builtins.input', lambda _: next(answers))
    monkeypatch.setattr(smoke.getpass, 'getpass', lambda _: warnings.warn('echo', getpass.GetPassWarning, stacklevel=2))
    assert smoke.main() == 1
    assert 'Test failed' in capsys.readouterr().err
