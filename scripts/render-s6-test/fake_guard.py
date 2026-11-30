#!/usr/bin/env python3
"""Synthetic guard for Docker lifecycle tests ONLY; never use as a real guard."""
import os
import socket
import time
import uuid
from pathlib import Path

mode = os.environ['S6_TEST_MODE']
print('FAKE_GUARD_START', flush=True)
instance = uuid.uuid4().hex
print(f'FAKE_GUARD_INSTANCE {instance} host={socket.gethostname()} pid={os.getpid()}', flush=True)
if mode == 'fail-before':
    raise SystemExit(1)
if mode not in ('success', 'fail-after'):
    raise SystemExit('unknown mode')
print(f'FAKE_GUARD_MODE {mode}', flush=True)
# Delay readiness so an incorrectly ungated CMD can be detected. This marker
# is synthetic and exists only within a disposable container's writable layer.
time.sleep(3)
print('FAKE_GUARD_DELAY_DONE', flush=True)
Path('/opt/data/synthetic-restore-complete').write_text(instance)
print('FAKE_GUARD_MARKER_WRITTEN', flush=True)
os.write(3, b'\n')
os.close(3)
print('FAKE_GUARD_READY', flush=True)
if mode == 'fail-after':
    time.sleep(5)
    print('FAKE_GUARD_EXITING_INTENTIONALLY', flush=True)
    raise SystemExit(1)
while True:
    time.sleep(60)
