#!/usr/bin/env python3
"""Isolated catalog + Storage round trip with synthetic data, not Render.

Hardcoded to a disposable test table and a separate bucket ending in -test.
Never prints keys. An interrupted/ambiguous call may leave test data behind.
"""
from __future__ import annotations

import getpass
import hashlib
import json
import re
import sqlite3
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
import warnings
from pathlib import Path

from cryptography.fernet import Fernet

if __package__:
    from . import render_state_backup as backup
    from . import supabase_snapshot_catalog as snapshots
    from . import supabase_storage_smoke as storage_smoke
else:
    import render_state_backup as backup
    import supabase_snapshot_catalog as snapshots
    import supabase_storage_smoke as storage_smoke


class TestCatalog(snapshots.Catalog):
    """Explicitly separate from public.hermes_snapshot_catalog."""

    def __init__(self, store: backup.Storage):
        super().__init__(store)
        self.url = self.url.rsplit('/', 1)[0] + '/hermes_snapshot_catalog_smoke_test'

    def remove_confirmed(self, snapshot_id: str) -> None:
        if not re.fullmatch(r'[0-9a-f]{32}', snapshot_id):
            raise ValueError('invalid test snapshot id')
        request = urllib.request.Request(
            self.url + '?snapshot_id=eq.' + snapshot_id + '&select=snapshot_id', method='DELETE',
            headers={'Authorization': 'Bearer ' + self.secret, 'apikey': self.secret,
                     'Accept': 'application/json', 'Prefer': 'return=representation'},
        )
        try:
            with urllib.request.build_opener(backup._NoRedirect()).open(request, timeout=30) as response:
                body = response.read(65537)
                if len(body) > 65536:
                    raise ValueError('catalog response too large')
                if json.loads(body) != [{'snapshot_id': snapshot_id}]:
                    raise RuntimeError('test row removal not confirmed')
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f'test catalog cleanup failed (HTTP {exc.code})') from None
        except urllib.error.URLError:
            raise RuntimeError('test catalog cleanup connection failed') from None


def run_smoke(store: backup.Storage) -> None:
    bucket = store.url.rsplit('/', 2)[-2]
    if not bucket.endswith('-test'):
        raise ValueError('a separate test bucket ending in -test is required')
    catalog = TestCatalog(store)
    if catalog.count() != 0:
        raise RuntimeError('test catalog must be empty before testing')
    key = Fernet.generate_key()
    snapshot_id = uuid.uuid4().hex
    object_name = f'snapshots/{snapshot_id}.fernet'
    with tempfile.TemporaryDirectory(prefix='hermes-catalog-smoke-') as tmp:
        home = Path(tmp) / 'source'
        home.mkdir()
        with sqlite3.connect(home / 'state.db') as db:
            db.execute('CREATE TABLE smoke (value TEXT NOT NULL)')
            db.execute("INSERT INTO smoke VALUES ('synthetic catalog test')")
        (home / 'memories').mkdir()
        (home / 'memories' / 'MEMORY.md').write_text('synthetic catalog memory', encoding='utf-8')
        data = backup.make_snapshot(home, key)
        row = {'snapshot_id': snapshot_id, 'size_bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        store.request('POST', data, object_name=object_name, upsert=False)
        # On an ambiguous insert response, leave both row and object alone for
        # operator review; the catalog commit may have succeeded.
        catalog.record(row)
        try:
            latest = catalog.latest()
            if latest.get('snapshot_id') != snapshot_id:
                raise RuntimeError('unexpected latest test snapshot')
            target = Path(tmp) / 'restored'
            snapshots.restore_latest(target, key, store, catalog)
            if (target / 'memories' / 'MEMORY.md').read_text(encoding='utf-8') != 'synthetic catalog memory':
                raise ValueError('restored test memory mismatch')
            with sqlite3.connect(f"{(target / 'state.db').resolve().as_uri()}?mode=ro", uri=True) as db:
                if db.execute('SELECT value FROM smoke').fetchone() != ('synthetic catalog test',):
                    raise ValueError('restored test database mismatch')
        finally:
            # Delete the object only after confirmed metadata removal. If the
            # response is ambiguous, retain it rather than guessing.
            catalog.remove_confirmed(snapshot_id)
            storage_smoke.delete_test_object(store, object_name)


def main() -> int:
    print('Synthetic catalog and Storage test; no real Hermes data is used.')
    print('Use a trusted device and a separate private bucket ending in -test.')
    try:
        url = input('Supabase project URL: ').strip()
        bucket = input('Disposable test bucket name: ').strip()
        if not bucket.endswith('-test'):
            raise ValueError('test bucket name must end in -test')
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            secret = getpass.getpass('Supabase service-role key (input hidden): ')
        run_smoke(backup.Storage(url, bucket, secret))
        print('PASS: synthetic encrypted snapshot uploaded, catalogued, restored and removed.')
        print('This does not test fenced leases, retention, Docker, or Render.')
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        print(f'Test failed: {type(exc).__name__}. Inspect the test catalog and bucket before retrying.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
