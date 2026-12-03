import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TREE = ROOT / 'scripts/render-s6-managed-test/s6-rc.d'
WEB = TREE / 'render-test-web'


def test_isolated_probe_service_depends_on_guard_and_has_bounded_stop():
    assert (WEB / 'type').read_text().strip() == 'longrun'
    assert (WEB / 'dependencies.d/hermes-backup-guard').is_file()
    assert (TREE / 'user/contents.d/render-test-web').is_file()
    assert int((WEB / 'timeout-kill').read_text()) == 10000
    assert int((WEB / 'timeout-down').read_text()) == 15000
    assert os.access(WEB / 'run', os.X_OK)
    dockerfile = (ROOT / 'Dockerfile.render-s6-managed-test').read_text()
    assert (ROOT / 'Dockerfile.render-s6-test').read_text() in dockerfile
    assert 'COPY scripts/render-s6-managed-test/s6-rc.d/ /etc/s6-overlay/s6-rc.d/' in dockerfile
    assert dockerfile.rstrip().endswith('CMD ["/bin/sleep", "infinity"]')


def test_probe_service_drops_privileges_and_executes_only_synthetic_server(tmp_path):
    stub = tmp_path / 's6-setuidgid'
    stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    stub.chmod(0o755)
    result = subprocess.run(['/bin/sh', str(WEB / 'run')], env={'PATH': str(tmp_path)},
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0
    assert result.stdout.splitlines() == [
        'hermes', '/opt/hermes/.venv/bin/python', '/opt/hermes-webui/scripts/render-s6-test/main.py',
    ]
