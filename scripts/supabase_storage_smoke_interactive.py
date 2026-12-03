#!/usr/bin/env python3
"""Run the disposable Supabase Storage smoke test from a trusted computer.

The service key is read without echo and is never written to configuration.
This is a storage-only test, not a Render deployment or a backup scheduler.
"""
from __future__ import annotations

import getpass
import sys
import warnings

if __package__:
    from . import render_state_backup as backup
    from . import supabase_storage_smoke as smoke
else:
    import render_state_backup as backup
    import supabase_storage_smoke as smoke


def main() -> int:
    print("Synthetic encrypted upload/restore test. Use a separate private bucket ending in -test.")
    print("Use a trusted computer; do not share or paste keys into chat.")
    try:
        url = input("Supabase project URL: ").strip()
        bucket = input("Disposable test bucket name: ").strip()
        if not bucket.endswith("-test"):
            print("Test aborted: bucket name must end in -test.", file=sys.stderr)
            return 1
        # Abort instead of accepting an echoed password on unsupported terminals.
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            secret = getpass.getpass("Supabase service-role key (input hidden): ")
        store = backup.Storage(url, bucket, secret)
        smoke.run_smoke(store)
        print("PASS: encrypted synthetic data uploaded, restored and test object removed.")
        print("This does not test the catalog, key isolation, or the Render service.")
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        # Never echo provider responses, keys or tracebacks.
        print(f"Test failed: {type(exc).__name__}. Check the test bucket for a leftover object.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
