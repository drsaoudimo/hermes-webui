import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CHECK = ROOT / 'scripts/render-backup-candidate-check.sh'


def run_check(**variables):
    return subprocess.run(['sh', str(CHECK)], env={'PATH': os.environ['PATH'], **variables},
                          capture_output=True, text=True, check=False)


def valid():
    return {'HERMES_S6_BACKUP_CANDIDATE': '1', 'HERMES_BACKUP_KEY': 'not-a-real-secret',
            'SUPABASE_SERVICE_ROLE_KEY': 'not-a-real-service-key',
            'SUPABASE_URL': 'https://project.supabase.co', 'SUPABASE_BUCKET': 'test-bucket'}


def test_candidate_requires_opt_in_and_accepts_env_keys():
    assert run_check().returncode != 0
    assert run_check(**valid()).returncode == 0


@pytest.mark.parametrize('missing', ['HERMES_BACKUP_KEY', 'SUPABASE_SERVICE_ROLE_KEY', 'SUPABASE_URL', 'SUPABASE_BUCKET'])
def test_missing_fields_fail_without_secret_output(missing):
    variables = valid()
    del variables[missing]
    result = run_check(**variables)
    assert result.returncode != 0 and missing in result.stderr
    assert 'not-a-real-secret' not in result.stderr + result.stdout
    assert 'not-a-real-service-key' not in result.stderr + result.stdout


def test_candidate_image_preserves_s6_and_has_fatal_guard():
    dockerfile = (ROOT / 'Dockerfile.render-backup-candidate').read_text()
    entrypoint = (ROOT / 'scripts/render-backup-candidate-entrypoint.sh').read_text()
    assert 'scripts/render-s6-candidate/s6-rc.d/ /etc/s6-overlay/s6-rc.d/' in dockerfile
    assert 'S6_BEHAVIOUR_IF_STAGE2_FAILS=2' in entrypoint
    assert 'S6_CMD_WAIT_FOR_SERVICES_MAXTIME=180000' in entrypoint
    assert '"$$" -ne 1' in entrypoint
    assert 'exec /opt/hermes/docker/entrypoint-dispatch.sh' in entrypoint
