#!/usr/bin/env python3
"""Build and exercise candidate s6 wiring using a fake guard and fake state.

Requires a local Docker daemon. Does not use Supabase, real keys or the WebUI.
Containers have networking disabled. This is NOT an end-to-end backup test.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAKE_GUARD = ROOT / 'scripts/render-s6-test/fake_guard.py'


def command(args, *, timeout=180, check=True):
    return subprocess.run(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          timeout=timeout, check=check)


def run_case(image: str, mode: str) -> None:
    name = f'hermes-s6-test-{uuid.uuid4().hex[:12]}'
    # A command that starts before the fake restore marker records an explicit
    # failure. In fail-after it stays alive so guard exit must halt the container.
    main = ('if [ ! -f /opt/data/synthetic-restore-complete ]; then '
            'echo CMD_BEFORE_RESTORE; exit 42; fi; '
            'echo CMD_AFTER_RESTORE; '
            + ('exec sleep 120' if mode == 'fail-after' else 'exit 0'))
    args = [
        'docker', 'run', '-d', '--name', name, '--network', 'none', '--memory', '512m',
        '--mount', f'type=bind,src={FAKE_GUARD},dst=/opt/hermes-webui/scripts/render_s6_guard.py,readonly',
        '-e', f'S6_TEST_MODE={mode}', '-e', 'HERMES_S6_BACKUP_CANDIDATE=1',
        '-e', 'HERMES_WEBUI_PASSWORD=synthetic-test-password',
        '-e', 'HERMES_BACKUP_KEY=synthetic-not-a-key',
        '-e', 'SUPABASE_SERVICE_ROLE_KEY=synthetic-not-a-key',
        '-e', 'SUPABASE_URL=https://synthetic.supabase.co', '-e', 'SUPABASE_BUCKET=synthetic-test',
        image, '/bin/sh', '-c', main,
    ]
    try:
        started = command(args, timeout=60, check=False)
        if started.returncode:
            raise RuntimeError(f'could not start {mode}:\n{started.stdout}')
        try:
            wait = command(['docker', 'wait', name], timeout=150, check=False)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f'{mode}: container did not exit within 150 seconds') from None
        if wait.returncode:
            raise RuntimeError(f'{mode}: docker wait failed: {wait.stdout}')
        try:
            code = int(wait.stdout.strip())
        except ValueError:
            raise RuntimeError(f'{mode}: unexpected docker wait output') from None
        logs = command(['docker', 'logs', name], timeout=30, check=False).stdout
        print(f'--- {mode}: container exit {code} ---\n{logs}', flush=True)
        if 'FAKE_GUARD_START' not in logs or 'CMD_BEFORE_RESTORE' in logs:
            raise RuntimeError(f'{mode}: guard did not start or CMD ran too early')
        if mode == 'fail-before':
            if code == 0 or 'FAKE_GUARD_READY' in logs or 'CMD_AFTER_RESTORE' in logs:
                raise RuntimeError('fail-before: expected failure without readiness or CMD')
        elif mode == 'success':
            if code != 0 or 'FAKE_GUARD_READY' not in logs or 'CMD_AFTER_RESTORE' not in logs:
                raise RuntimeError('success: expected readiness and CMD after restore')
        elif code == 0 or 'FAKE_GUARD_READY' not in logs or 'CMD_AFTER_RESTORE' not in logs:
            raise RuntimeError('fail-after: expected CMD start followed by container failure')
    finally:
        command(['docker', 'rm', '-f', '-v', name], timeout=60, check=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', default='hermes-backup-candidate-s6-test', help='local image tag')
    parser.add_argument('--skip-build', action='store_true', help='use an existing local image')
    args = parser.parse_args()
    try:
        if not args.skip_build:
            print('Building candidate image; no image will be published.', flush=True)
            subprocess.run(['docker', 'build', '-f', 'Dockerfile.render-backup-candidate',
                            '-t', args.image, '.'], cwd=ROOT, timeout=1800, check=True)
        for mode in ('fail-before', 'success', 'fail-after'):
            run_case(args.image, mode)
        print('PASS: synthetic s6 readiness and shutdown checks. Real backup was not tested.')
        return 0
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired, RuntimeError) as exc:
        print(f'Docker lifecycle test failed: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
