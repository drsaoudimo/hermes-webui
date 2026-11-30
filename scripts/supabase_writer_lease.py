#!/usr/bin/env python3
"""Draft RPC client for the uninstalled writer-fencing SQL. Not used by Render."""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
import urllib.error
import urllib.request
import uuid

if __package__:
    from . import render_state_backup as backup
    from . import supabase_snapshot_catalog as snapshots
else:
    import render_state_backup as backup
    import supabase_snapshot_catalog as snapshots


class WriterLease:
    def __init__(self, store: backup.Storage):
        self._url = store.url.split('/storage/v1/object/', 1)[0] + '/rest/v1/rpc/'
        self._secret = store.secret
        self._storage_url = store.url
        self._bucket = store.url.rsplit('/', 2)[-2]
        self._holder = str(uuid.uuid4())
        self._generation: int | None = None

    def _rpc(self, name: str, payload: dict):
        req = urllib.request.Request(self._url + name, method='POST', data=json.dumps(payload).encode(), headers={
            'Authorization': 'Bearer ' + self._secret, 'apikey': self._secret,
            'Content-Type': 'application/json', 'Accept': 'application/json',
        })
        try:
            with urllib.request.build_opener(backup._NoRedirect()).open(req, timeout=30) as response:
                raw = response.read(4097)
                if len(raw) > 4096:
                    raise ValueError('RPC response too large')
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f'lease RPC failed (HTTP {exc.code})') from None
        except urllib.error.URLError:
            raise RuntimeError('lease RPC connection failed') from None

    def _check_store(self, store: backup.Storage) -> None:
        if store.url != self._storage_url:
            raise ValueError('lease and Storage must use the same project and bucket')

    def _credentials(self) -> dict:
        if self._generation is None:
            raise RuntimeError('no acquired lease')
        return {'p_holder': self._holder, 'p_generation': self._generation}

    def acquire(self) -> int:
        if self._generation is not None:
            raise RuntimeError('lease already acquired')
        generation = self._rpc('hermes_snapshot_lease_acquire', {'p_holder': self._holder})
        if type(generation) is not int or generation <= 0:
            raise ValueError('invalid lease generation')
        self._generation = generation
        return generation

    def renew(self) -> None:
        credentials = self._credentials()
        try:
            if self._rpc('hermes_snapshot_lease_renew', credentials) is not True:
                raise RuntimeError('writer lease lost')
        except Exception:
            # Ambiguous timeouts and failures are treated as lease loss. Never
            # reuse this local lease after uncertainty.
            self._generation = None
            raise

    def release(self) -> None:
        credentials = self._credentials()
        self._generation = None
        if self._rpc('hermes_snapshot_lease_release', credentials) is not True:
            raise RuntimeError('writer lease lost')

    def publish(self, row: dict, *, max_versions: int = 144) -> None:
        snapshot_id, size, digest = snapshots._validated_row(row)
        if type(max_versions) is not int or not 2 <= max_versions <= 1440:
            raise ValueError('invalid version limit')
        payload = {**self._credentials(), 'p_bucket': self._bucket, 'p_snapshot_id': snapshot_id,
                   'p_size_bytes': size, 'p_sha256': digest, 'p_max_versions': max_versions}
        self._rpc('hermes_snapshot_publish', payload)

    def is_initialized(self) -> bool:
        result = self._rpc('hermes_snapshot_is_initialized', {'p_bucket': self._bucket})
        if type(result) is not bool:
            raise ValueError('invalid bootstrap status')
        return result

    def bootstrap_check(self) -> None:
        if self._rpc('hermes_snapshot_bootstrap_check', {**self._credentials(), 'p_bucket': self._bucket}) is not True:
            raise RuntimeError('bootstrap preconditions not confirmed')

    def bootstrap_publish(self, row: dict) -> None:
        snapshot_id, size, digest = snapshots._validated_row(row)
        self._rpc('hermes_snapshot_bootstrap_publish', {
            **self._credentials(), 'p_bucket': self._bucket, 'p_snapshot_id': snapshot_id,
            'p_size_bytes': size, 'p_sha256': digest,
        })

    def prune_oldest(self, *, retain: int) -> str | None:
        """Return only an ID confirmed removed from the catalog under fencing."""
        if type(retain) is not int or not 2 <= retain <= 1440:
            raise ValueError('invalid retention count')
        result = self._rpc('hermes_snapshot_prune_oldest', {**self._credentials(), 'p_bucket': self._bucket, 'p_retain': retain})
        if result is not None and (not isinstance(result, str) or not re.fullmatch(r'[0-9a-f]{32}', result)):
            raise ValueError('invalid pruned snapshot id')
        return result


def bootstrap_empty(store: backup.Storage, lease: WriterLease, key: bytes, *, confirm_empty: bool = False) -> str:
    """One-time blank-state bootstrap, not an import of existing Render data.

    The caller must acquire and maintain the lease. Any failure after upload can
    leave an orphan. Do not retry or delete automatically after an ambiguous RPC.
    """
    if confirm_empty is not True:
        raise ValueError('explicit confirmation of blank-state bootstrap required')
    lease._check_store(store)
    lease.bootstrap_check()
    with tempfile.TemporaryDirectory(prefix='hermes-bootstrap-') as directory:
        from pathlib import Path
        home = Path(directory)
        (home / 'memories').mkdir()
        (home / 'memories' / 'MEMORY.md').write_bytes(b'')
        data = backup.make_snapshot(home, key)
    snapshot_id = uuid.uuid4().hex
    row = {'snapshot_id': snapshot_id, 'size_bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    snapshots._validated_row(row)
    name = f'snapshots/{snapshot_id}.fernet'
    store.request('POST', data, object_name=name, upsert=False)
    if store.request('GET', object_name=name) != data:
        raise ValueError('bootstrap object verification failed')
    lease.renew()
    lease.bootstrap_publish(row)
    return snapshot_id


def delete_unindexed_version(store: backup.Storage, snapshot_id: str) -> None:
    """Delete only a confirmed pruned object; caller must preserve that invariant."""
    if not isinstance(snapshot_id, str) or not re.fullmatch(r'[0-9a-f]{32}', snapshot_id):
        raise ValueError('invalid snapshot id')
    name = f'snapshots/{snapshot_id}.fernet'
    bucket_url = store.url.rsplit('/', 1)[0]
    request = urllib.request.Request(bucket_url, method='DELETE', data=json.dumps({'prefixes': [name]}).encode(), headers={
        'Authorization': 'Bearer ' + store.secret, 'apikey': store.secret, 'Content-Type': 'application/json',
    })
    try:
        with urllib.request.build_opener(backup._NoRedirect()).open(request, timeout=30) as response:
            raw = response.read(65537)
            if len(raw) > 65536:
                raise ValueError('Storage response too large')
            deleted = json.loads(raw)
            bucket = bucket_url.rsplit('/', 1)[-1]
            if (not isinstance(deleted, list) or len(deleted) != 1 or
                    not isinstance(deleted[0], dict) or deleted[0].get('name') not in (name, bucket + '/' + name)):
                raise RuntimeError('Storage did not confirm removal')
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'Storage cleanup failed (HTTP {exc.code})') from None
    except urllib.error.URLError:
        raise RuntimeError('Storage cleanup connection failed') from None


def prune_one_version(store: backup.Storage, lease: WriterLease, *, retain: int) -> bool:
    """Prune metadata first; only then delete the confirmed orphan object.

    Never delete on RPC failure or an ambiguous result. A crash between the
    steps or a failed deletion leaves an orphan requiring operator investigation.
    """
    lease._check_store(store)
    snapshot_id = lease.prune_oldest(retain=retain)
    if snapshot_id is None:
        return False
    delete_unindexed_version(store, snapshot_id)
    return True


def upload_fenced_version(home, key: bytes, store: backup.Storage, catalog: snapshots.Catalog, lease: WriterLease, *, max_versions: int = 144) -> str:
    """Draft fenced upload; publication is checked by the database atomically.

    A rejected or ambiguous publication leaves the object intact for manual
    investigation. The caller must maintain the lease while making a snapshot;
    it must stop the agent if renewal becomes uncertain. Not wired to Render.
    """
    if type(max_versions) is not int or not 2 <= max_versions <= 1440:
        raise ValueError('invalid version limit')
    lease._check_store(store)
    lease._credentials()  # Fail before allocating or uploading without a lease.
    # Avoid creating an orphan on every retry once the cap is reached. This is
    # only an optimization; publish checks the count again under the lease lock.
    count = catalog.count()
    if type(count) is not int or count < 1:
        raise RuntimeError('initialized catalog unexpectedly empty or invalid')
    if count >= max_versions:
        raise RuntimeError('snapshot version limit reached')
    data = backup.make_snapshot(home, key)
    snapshot_id = uuid.uuid4().hex
    row = {'snapshot_id': snapshot_id, 'size_bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    snapshots._validated_row(row)
    object_name = f'snapshots/{snapshot_id}.fernet'
    store.request('POST', data, object_name=object_name, upsert=False)
    # Confirm the object is retrievable intact before catalog publication.
    # An error here can still leave an uncatalogued object.
    if store.request('GET', object_name=object_name) != data:
        raise ValueError('uploaded snapshot verification failed')
    lease.publish(row, max_versions=max_versions)
    return snapshot_id


def rolling_backup(home, key: bytes, store: backup.Storage, catalog: snapshots.Catalog,
                   lease: WriterLease, *, retain: int = 144) -> str:
    """Draft bounded rotation: publish and verify new data before pruning.

    One excess version is permitted transiently for crash recovery. Orphans are
    never automatically cleaned; byte quotas and operator monitoring are still
    necessary. Not connected to the lifecycle prototype or Render.
    """
    if type(retain) is not int or not 2 <= retain <= 1439:
        raise ValueError('retain must be between 2 and 1439')
    lease._check_store(store)
    lease._credentials()
    count = catalog.count()
    if type(count) is not int or count < 1 or count > retain + 1:
        raise RuntimeError('catalog count exceeds expected rolling limit')
    if count == retain + 1:
        if not prune_one_version(store, lease, retain=retain):
            raise RuntimeError('unable to recover excess version')
    ident = upload_fenced_version(home, key, store, catalog, lease, max_versions=retain + 1)
    prune_one_version(store, lease, retain=retain)
    return ident
