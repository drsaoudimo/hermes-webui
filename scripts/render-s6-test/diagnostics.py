"""Disposable-process diagnostics for the synthetic s6 test; no secrets."""
import os
import subprocess
from pathlib import Path

_ALLOWED_PROC_FIELDS = frozenset(('Name', 'Pid', 'PPid', 'Uid', 'Gid', 'CapEff', 'NoNewPrivs', 'Seccomp'))


def proc_status(pid):
    try:
        lines = Path(f'/proc/{pid}/status').read_text().splitlines()
        return ' '.join(line.replace('\t', ' ') for line in lines
                        if line.partition(':')[0] in _ALLOWED_PROC_FIELDS)
    except OSError as exc:
        return f'unavailable={type(exc).__name__}'


def sv_status():
    try:
        result = subprocess.run(['/command/s6-svstat', '/run/s6-rc/servicedirs/render-test-web'],
                                capture_output=True, text=True, timeout=2, check=False)
        # Only s6 status and exit code; discard stderr and cap the response.
        return f'rc={result.returncode} status={result.stdout.strip()[:512]}'
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f'unavailable={type(exc).__name__}'


def report(instance):
    pid, parent = os.getpid(), os.getppid()
    print(f'CMD_PROC {instance} self={proc_status(pid)}', flush=True)
    print(f'CMD_PARENT {instance} {proc_status(parent)}', flush=True)
    print(f'CMD_S6_STATUS {instance} {sv_status()}', flush=True)
