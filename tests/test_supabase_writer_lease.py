import io
import json
import urllib.error

import pytest

from scripts.render_state_backup import Storage
from scripts.supabase_writer_lease import WriterLease, upload_fenced_version
from cryptography.fernet import Fernet


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_lease_rpc_protocol_and_fenced_publish(monkeypatch):
    calls = []
    results = iter([b'7', b'true', b'null', b'true'])

    class Opener:
        def open(self, request, timeout):
            calls.append(request)
            return Response(next(results))

    monkeypatch.setattr('urllib.request.build_opener', lambda *_: Opener())
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    assert lease.acquire() == 7
    lease.renew()
    row = {'snapshot_id': 'a' * 32, 'size_bytes': 100, 'sha256': 'b' * 64}
    lease.publish(row, max_versions=4)
    lease.release()
    payloads = [json.loads(call.data) for call in calls]
    assert len({payload['p_holder'] for payload in payloads}) == 1
    assert payloads[1]['p_generation'] == payloads[2]['p_generation'] == 7
    assert payloads[2]['p_snapshot_id'] == row['snapshot_id']
    assert payloads[2]['p_max_versions'] == 4
    assert calls[2].full_url.endswith('/rest/v1/rpc/hermes_snapshot_publish')
    assert calls[2].get_header('Authorization') == 'Bearer secret'
    with pytest.raises(RuntimeError, match='no acquired lease'):
        lease.publish(row)


@pytest.mark.parametrize('result', [False, None, 1])
def test_failed_renewal_invalidates_local_lease(monkeypatch, result):
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    monkeypatch.setattr(lease, '_rpc', lambda name, payload: 1 if name.endswith('acquire') else result)
    lease.acquire()
    with pytest.raises(RuntimeError):
        lease.renew()
    with pytest.raises(RuntimeError, match='no acquired lease'):
        lease.renew()


def test_ambiguous_renewal_invalidates_lease(monkeypatch):
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    lease._generation = 3
    monkeypatch.setattr(lease, '_rpc', lambda *_: (_ for _ in ()).throw(RuntimeError('timeout')))
    with pytest.raises(RuntimeError, match='timeout'):
        lease.renew()
    with pytest.raises(RuntimeError, match='no acquired lease'):
        lease.release()


def test_lease_http_errors_never_echo_response_or_secret(monkeypatch):
    class Opener:
        def open(self, request, timeout):
            raise urllib.error.HTTPError(request.full_url, 403, 'secret', {}, io.BytesIO(b'secret'))

    monkeypatch.setattr('urllib.request.build_opener', lambda *_: Opener())
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    with pytest.raises(RuntimeError) as error:
        lease.acquire()
    assert '403' in str(error.value)
    assert 'secret' not in str(error.value)


def test_rejects_invalid_rpc_generation_and_metadata(monkeypatch):
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    monkeypatch.setattr(lease, '_rpc', lambda *_: True)
    with pytest.raises(ValueError, match='generation'):
        lease.acquire()
    with pytest.raises(ValueError, match='snapshot id'):
        lease.publish({'snapshot_id': '../bad', 'size_bytes': 1, 'sha256': 'a' * 64})


def test_fenced_upload_then_publish_and_recover_with_catalog(tmp_path, monkeypatch):
    from scripts import supabase_snapshot_catalog as snapshots
    from tests.test_supabase_snapshot_catalog import MemoryCatalog, MemoryStore

    home = tmp_path / 'home'
    (home / 'memories').mkdir(parents=True)
    (home / 'memories' / 'MEMORY.md').write_text('synthetic data')
    key = Fernet.generate_key()
    store = MemoryStore()
    catalog = MemoryCatalog()
    catalog.rows = [{'snapshot_id': '0' * 32}]
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    lease._generation = 1

    def rpc(name, payload):
        assert name == 'hermes_snapshot_publish'
        assert f"snapshots/{payload['p_snapshot_id']}.fernet" in store.objects
        catalog.record({'snapshot_id': payload['p_snapshot_id'], 'size_bytes': payload['p_size_bytes'], 'sha256': payload['p_sha256']})

    monkeypatch.setattr(lease, '_rpc', rpc)
    ident = upload_fenced_version(home, key, store, catalog, lease)
    assert catalog.latest()['snapshot_id'] == ident
    target = tmp_path / 'restored'
    snapshots.restore_latest(target, key, store, catalog)
    assert (target / 'memories' / 'MEMORY.md').read_text() == 'synthetic data'


def test_rejected_publication_leaves_object_alone(tmp_path, monkeypatch):
    from tests.test_supabase_snapshot_catalog import MemoryCatalog, MemoryStore

    home = tmp_path / 'home'
    (home / 'memories').mkdir(parents=True)
    (home / 'memories' / 'MEMORY.md').write_text('synthetic data')
    store = MemoryStore()
    catalog = MemoryCatalog()
    catalog.rows = [{'snapshot_id': '0' * 32}]
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    lease._generation = 1
    monkeypatch.setattr(lease, '_rpc', lambda *_: (_ for _ in ()).throw(RuntimeError('rejected')))
    with pytest.raises(RuntimeError, match='rejected'):
        upload_fenced_version(home, Fernet.generate_key(), store, catalog, lease)
    assert len(store.objects) == 1


def test_fenced_upload_checks_lease_and_limit_before_upload(tmp_path):
    from tests.test_supabase_snapshot_catalog import MemoryCatalog, MemoryStore

    store = MemoryStore()
    catalog = MemoryCatalog()
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    with pytest.raises(ValueError, match='limit'):
        upload_fenced_version(tmp_path, Fernet.generate_key(), store, catalog, lease, max_versions=1)
    with pytest.raises(RuntimeError, match='no acquired lease'):
        upload_fenced_version(tmp_path, Fernet.generate_key(), store, catalog, lease)
    assert not store.objects


def test_count_cap_stops_upload_before_creating_orphan(tmp_path):
    from tests.test_supabase_snapshot_catalog import MemoryCatalog, MemoryStore

    store = MemoryStore()
    catalog = MemoryCatalog()
    catalog.rows = [{}, {}]
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    lease._generation = 1
    with pytest.raises(RuntimeError, match='limit reached'):
        upload_fenced_version(tmp_path, Fernet.generate_key(), store, catalog, lease, max_versions=2)
    assert not store.objects


def test_prune_removes_only_id_confirmed_by_catalog(monkeypatch):
    from scripts.supabase_writer_lease import prune_one_version

    store = Storage('https://project.supabase.co', 'private', 'secret')
    lease = WriterLease(store)
    lease._generation = 9
    events = []
    ident = 'c' * 32

    def rpc(name, payload):
        events.append(('rpc', name, payload))
        return ident

    class Opener:
        def open(self, request, timeout):
            events.append(('delete', request))
            return Response(json.dumps([{'name': 'snapshots/' + ident + '.fernet'}]).encode())

    monkeypatch.setattr(lease, '_rpc', rpc)
    monkeypatch.setattr('urllib.request.build_opener', lambda *_: Opener())
    assert prune_one_version(store, lease, retain=2)
    assert events[0][1] == 'hermes_snapshot_prune_oldest'
    assert events[0][2]['p_generation'] == 9
    assert events[1][1].method == 'DELETE'
    assert json.loads(events[1][1].data) == {'prefixes': ['snapshots/' + ident + '.fernet']}


@pytest.mark.parametrize('result', [None, '../invalid', 4])
def test_prune_never_deletes_without_valid_confirmation(monkeypatch, result):
    from scripts.supabase_writer_lease import prune_one_version

    store = Storage('https://project.supabase.co', 'private', 'secret')
    lease = WriterLease(store)
    lease._generation = 1
    monkeypatch.setattr(lease, '_rpc', lambda *_: result)
    monkeypatch.setattr('urllib.request.build_opener', lambda *_: pytest.fail('must not delete'))
    if result is None:
        assert prune_one_version(store, lease, retain=2) is False
    else:
        with pytest.raises(ValueError, match='pruned snapshot'):
            prune_one_version(store, lease, retain=2)


def test_ambiguous_prune_rpc_does_not_delete(monkeypatch):
    from scripts.supabase_writer_lease import prune_one_version

    store = Storage('https://project.supabase.co', 'private', 'secret')
    lease = WriterLease(store)
    lease._generation = 1
    monkeypatch.setattr(lease, '_rpc', lambda *_: (_ for _ in ()).throw(TimeoutError()))
    monkeypatch.setattr('urllib.request.build_opener', lambda *_: pytest.fail('must not delete'))
    with pytest.raises(TimeoutError):
        prune_one_version(store, lease, retain=2)


def test_upload_verification_failure_never_publishes(tmp_path, monkeypatch):
    from tests.test_supabase_snapshot_catalog import MemoryCatalog, MemoryStore

    home = tmp_path / 'home'
    (home / 'memories').mkdir(parents=True)
    (home / 'memories' / 'MEMORY.md').write_text('synthetic')

    class CorruptStore(MemoryStore):
        def request(self, method, *args, **kwargs):
            if method == 'GET':
                return b'wrong'
            return super().request(method, *args, **kwargs)

    store = CorruptStore()
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    lease._generation = 1
    monkeypatch.setattr(lease, '_rpc', lambda *_: pytest.fail('must not publish'))
    catalog = MemoryCatalog()
    catalog.rows = [{'snapshot_id': '0' * 32}]
    with pytest.raises(ValueError, match='verification'):
        upload_fenced_version(home, Fernet.generate_key(), store, catalog, lease)
    assert len(store.objects) == 1


def test_rolling_publishes_verified_new_version_before_prune(tmp_path, monkeypatch):
    from scripts import supabase_writer_lease as module
    from tests.test_supabase_snapshot_catalog import MemoryCatalog, MemoryStore

    home = tmp_path / 'home'
    (home / 'memories').mkdir(parents=True)
    (home / 'memories' / 'MEMORY.md').write_text('synthetic')
    store, catalog = MemoryStore(), MemoryCatalog()
    catalog.rows = [{'snapshot_id': 'a' * 32}, {'snapshot_id': 'b' * 32}]
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    lease._generation = 1
    events = []

    def rpc(name, payload):
        assert name == 'hermes_snapshot_publish'
        assert store.objects['snapshots/' + payload['p_snapshot_id'] + '.fernet']
        events.append('published')
        catalog.record({'snapshot_id': payload['p_snapshot_id']})

    def prune(store, lease, *, retain):
        events.append('pruned')
        assert len(catalog.rows) == retain + 1
        catalog.rows.pop(0)
        return True

    monkeypatch.setattr(lease, '_rpc', rpc)
    monkeypatch.setattr(module, 'prune_one_version', prune)
    ident = module.rolling_backup(home, Fernet.generate_key(), store, catalog, lease, retain=2)
    assert events == ['published', 'pruned']
    assert [row['snapshot_id'] for row in catalog.rows] == ['b' * 32, ident]


def test_rolling_fails_closed_if_unexpected_number_of_versions(tmp_path, monkeypatch):
    from scripts import supabase_writer_lease as module
    from tests.test_supabase_snapshot_catalog import MemoryCatalog, MemoryStore

    store, catalog = MemoryStore(), MemoryCatalog()
    catalog.rows = [{}] * 4
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    lease._generation = 1
    monkeypatch.setattr(module, 'prune_one_version', lambda *_args, **_kwargs: pytest.fail('must not prune'))
    with pytest.raises(RuntimeError, match='count'):
        module.rolling_backup(tmp_path, Fernet.generate_key(), store, catalog, lease, retain=2)
    assert not store.objects


def test_bootstrap_explicit_confirmation_before_any_network(tmp_path, monkeypatch):
    from scripts.supabase_writer_lease import bootstrap_empty
    from tests.test_supabase_snapshot_catalog import MemoryStore

    store = MemoryStore()
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    monkeypatch.setattr(lease, '_rpc', lambda *_: pytest.fail('must not make RPC'))
    with pytest.raises(ValueError, match='explicit confirmation'):
        bootstrap_empty(store, lease, Fernet.generate_key())
    assert not store.objects


def test_bootstrap_checks_upload_renews_and_publishes_blank_snapshot(monkeypatch, tmp_path):
    from scripts import render_state_backup
    from scripts.supabase_writer_lease import bootstrap_empty
    from tests.test_supabase_snapshot_catalog import MemoryStore

    store = MemoryStore()
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    lease._generation = 4
    calls = []

    def rpc(name, payload):
        calls.append((name, payload))
        if name in ('hermes_snapshot_bootstrap_check', 'hermes_snapshot_lease_renew'):
            return True
        assert name == 'hermes_snapshot_bootstrap_publish'
        assert 'snapshots/' + payload['p_snapshot_id'] + '.fernet' in store.objects
        return None

    monkeypatch.setattr(lease, '_rpc', rpc)
    key = Fernet.generate_key()
    ident = bootstrap_empty(store, lease, key, confirm_empty=True)
    assert [item[0] for item in calls] == ['hermes_snapshot_bootstrap_check', 'hermes_snapshot_lease_renew', 'hermes_snapshot_bootstrap_publish']
    assert all(item[1].get('p_bucket', 'private') == 'private' for item in calls)
    home = tmp_path / 'restored'
    render_state_backup.restore_snapshot(home, key, store.objects['snapshots/' + ident + '.fernet'])
    assert (home / 'memories/MEMORY.md').read_bytes() == b''
    assert not (home / 'state.db').exists()


def test_bootstrap_rpc_failure_after_upload_preserves_orphan(monkeypatch):
    from scripts.supabase_writer_lease import bootstrap_empty
    from tests.test_supabase_snapshot_catalog import MemoryStore

    store = MemoryStore()
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    lease._generation = 1

    def rpc(name, payload):
        if name == 'hermes_snapshot_bootstrap_publish':
            raise TimeoutError()
        return True

    monkeypatch.setattr(lease, '_rpc', rpc)
    with pytest.raises(TimeoutError):
        bootstrap_empty(store, lease, Fernet.generate_key(), confirm_empty=True)
    assert len(store.objects) == 1


def test_wrong_store_prevents_all_version_operations(monkeypatch, tmp_path):
    from scripts.supabase_writer_lease import bootstrap_empty, prune_one_version
    from tests.test_supabase_snapshot_catalog import MemoryCatalog, MemoryStore

    store = MemoryStore()
    store.url = 'https://another.supabase.co/storage/v1/object/private/hermes-snapshot.fernet'
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    lease._generation = 1
    monkeypatch.setattr(lease, '_rpc', lambda *_: pytest.fail('must not make RPC'))
    with pytest.raises(ValueError, match='same project'):
        bootstrap_empty(store, lease, Fernet.generate_key(), confirm_empty=True)
    with pytest.raises(ValueError, match='same project'):
        prune_one_version(store, lease, retain=2)
    with pytest.raises(ValueError, match='same project'):
        upload_fenced_version(tmp_path, Fernet.generate_key(), store, MemoryCatalog(), lease)
    assert not store.objects


def test_missing_catalog_after_initialization_refuses_new_upload(tmp_path, monkeypatch):
    from scripts import supabase_writer_lease as module
    from tests.test_supabase_snapshot_catalog import MemoryCatalog, MemoryStore

    store, catalog = MemoryStore(), MemoryCatalog()
    lease = WriterLease(Storage('https://project.supabase.co', 'private', 'secret'))
    lease._generation = 1
    monkeypatch.setattr(lease, '_rpc', lambda *_: pytest.fail('must not publish'))
    monkeypatch.setattr(module, 'prune_one_version', lambda *_args, **_kwargs: pytest.fail('must not prune'))
    with pytest.raises(RuntimeError, match='empty'):
        upload_fenced_version(tmp_path, Fernet.generate_key(), store, catalog, lease)
    with pytest.raises(RuntimeError, match='count'):
        module.rolling_backup(tmp_path, Fernet.generate_key(), store, catalog, lease, retain=2)
    assert not store.objects
