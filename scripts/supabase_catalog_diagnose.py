#!/usr/bin/env python3
"""Instrument the isolated synthetic catalog smoke test, without logging secrets.

Run only after confirming the test table and bucket are empty. This repeats the
synthetic upload and targeted cleanup; it does not test Render or fencing.
"""
from __future__ import annotations

import re

try:
    from . import supabase_catalog_smoke_interactive as smoke
except ImportError:
    import supabase_catalog_smoke_interactive as smoke


def trace(owner, name: str) -> None:
    original = getattr(owner, name)

    def wrapped(*args, **kwargs):
        label = name
        if owner is smoke.backup.Storage and name == 'request':
            label += '_' + (args[1] if len(args) > 1 and args[1] in ('GET', 'POST', 'DELETE') else 'OTHER')
        print('START', label, flush=True)
        try:
            result = original(*args, **kwargs)
        except Exception as exc:
            http = re.search(r'\bHTTP (\d{3})\b', str(exc))
            print('FAIL', label, type(exc).__name__, 'HTTP', http.group(1) if http else 'none', flush=True)
            raise
        print('OK', label, flush=True)
        return result

    setattr(owner, name, wrapped)


def main() -> int:
    for owner, name in (
        (smoke.backup.Storage, 'request'),
        (smoke.TestCatalog, 'count'),
        (smoke.TestCatalog, 'record'),
        (smoke.TestCatalog, 'latest'),
        (smoke.TestCatalog, 'remove_confirmed'),
        (smoke.storage_smoke, 'delete_test_object'),
        (smoke.snapshots, 'restore_latest'),
    ):
        trace(owner, name)
    return smoke.main()


if __name__ == '__main__':
    raise SystemExit(main())
