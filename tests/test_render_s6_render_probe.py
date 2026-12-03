import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / 'scripts/render-s6-test/entrypoint.sh'


def run_probe(tmp_path, mode):
    # Intercept env to inspect the environment allowlist without starting s6.
    fake_env = tmp_path / 'env'
    fake_env.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    fake_env.chmod(0o755)
    return subprocess.run(['/bin/sh', str(PROBE)], env={
        'PATH': str(tmp_path), 'S6_TEST_MODE': mode, 'PORT': '12345',
        'SUPABASE_SERVICE_ROLE_KEY': 'real-key-must-not-pass',
        'TELEGRAM_BOT_TOKEN': 'real-token-must-not-pass',
    }, capture_output=True, text=True, check=False)


def test_render_probe_clears_environment_and_only_supplies_synthetic_keys(tmp_path):
    result = run_probe(tmp_path, 'success')
    assert result.returncode == 0
    assert '-i\n' in result.stdout
    assert 'PORT=12345' in result.stdout and 'S6_TEST_MODE=success' in result.stdout
    assert 'SUPABASE_SERVICE_ROLE_KEY=synthetic-not-a-key' in result.stdout
    assert '/opt/hermes/bin:/opt/hermes/.venv/bin:/opt/data/.local/bin:' in result.stdout
    assert 'real-key-must-not-pass' not in result.stdout
    assert 'real-token-must-not-pass' not in result.stdout
    assert 'TELEGRAM_BOT_TOKEN=' not in result.stdout


def test_render_probe_rejects_unknown_mode(tmp_path):
    result = run_probe(tmp_path, 'unexpected')
    assert result.returncode != 0
    assert 'Invalid test mode' in result.stderr


def test_probe_dockerfile_mirrors_candidate_and_overrides_guard_and_cmd():
    candidate = (ROOT / 'Dockerfile.render-backup-candidate').read_text()
    probe = (ROOT / 'Dockerfile.render-s6-test').read_text()
    assert candidate in probe
    assert 'COPY scripts/render-s6-test/fake_guard.py /opt/hermes-webui/scripts/render_s6_guard.py' in probe
    assert probe.rfind('scripts/render-s6-test/entrypoint.sh') > probe.rfind('scripts/render-backup-candidate-entrypoint.sh')
    assert probe.rfind('scripts/render-s6-test/main.py') > probe.rfind('/opt/hermes-webui/server.py')
