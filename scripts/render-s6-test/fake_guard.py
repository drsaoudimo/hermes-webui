#!/usr/bin/env python3
"""Synthetic guard for Docker lifecycle tests ONLY; never use as a real guard."""
import os
import time
from pathlib import Path

mode = os.environ['S6_TEST_MODE']
print('FAKE_GUARD_START', flush=True)
if mode == 'fail-before':
    raise SystemExit(1)
if mode not in ('success', 'fail-after'):
    raise SystemExit('unknown mode')
# Delay readiness so an incorrectly ungated CMD can be detected. This marker
# is synthetic and exists only within a disposable container's writable layer.
time.sleep(3)
Path('/opt/data/synthetic-restore-complete').write_text('synthetic')
os.write(3, b'\n')
os.close(3)
print('FAKE_GUARD_READY', flush=True)
if mode == 'fail-after':
    time.sleep(5)
    raise SystemExit(1)
while True:
    time.sleep(60)
