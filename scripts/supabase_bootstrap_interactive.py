#!/usr/bin/env python3
"""UNTESTED one-time blank-state bootstrap; never imports a running Render home.

Do not run until the candidate SQL and isolated end-to-end tests are approved.
Secrets are requested without echo; they must be saved securely by the operator.
"""
from __future__ import annotations

import getpass
import sys
import warnings

from cryptography.fernet import Fernet

if __package__:
    from . import render_state_backup as backup
    from . import supabase_writer_lease as writer
else:
    import render_state_backup as backup
    import supabase_writer_lease as writer


def main() -> int:
    print('UNTESTED: this creates a BLANK initial state; it does not back up existing Render data.')
    print('Requires a new private, empty bucket and the candidate SQL already installed.')
    print('Keep both keys private. The Fernet key must be saved securely before running.')
    try:
        url = input('Supabase project URL: ').strip()
        bucket = input('Private empty backup bucket name: ').strip()
        if input('Type CREATE BLANK STATE to confirm: ') != 'CREATE BLANK STATE':
            print('Cancelled.')
            return 1
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            secret = getpass.getpass('Supabase service-role key (hidden): ')
            key = getpass.getpass('Saved Fernet backup key (hidden): ').encode('ascii')
            repeated_key = getpass.getpass('Repeat the saved Fernet key (hidden): ').encode('ascii')
        Fernet(key)
        if key != repeated_key:
            raise ValueError('backup keys do not match')
        store = backup.Storage(url, bucket, secret)
        lease = writer.WriterLease(store)
        lease.acquire()
        # Do not release even on failure: if an RPC result is ambiguous, let
        # the lease expire and require operator review instead of racing retry.
        ident = writer.bootstrap_empty(store, lease, key, confirm_empty=True)
        print(f'Blank state initialized: {ident}')
        print('Wait for the writer lease to expire before starting the test service.')
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        print(f'Bootstrap failed: {type(exc).__name__}. Stop; inspect the bucket and catalog before retrying.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
