import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CHECK = ROOT / "scripts" / "render-experiment-check.sh"


def preflight(**variables):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **variables}
    return subprocess.run(["sh", str(CHECK)], env=env, capture_output=True, text=True, check=False)


def test_fails_closed_without_opt_in_or_password():
    assert preflight().returncode != 0
    result = preflight(HERMES_RENDER_EPHEMERAL_TEST="1")
    assert result.returncode != 0
    assert "password" in result.stderr


def test_rejects_unprotected_telegram_and_backup_secrets():
    base = {"HERMES_RENDER_EPHEMERAL_TEST": "1", "HERMES_WEBUI_PASSWORD": "strong-test-password"}
    token = "do-not-log-this-bot-token"
    result = preflight(**base, TELEGRAM_BOT_TOKEN=token)
    assert result.returncode != 0
    assert token not in result.stderr + result.stdout
    assert preflight(**base, TELEGRAM_BOT_TOKEN=token, TELEGRAM_ALLOWED_USERS="123\n456").returncode != 0
    result = preflight(**base, HERMES_BACKUP_KEY="do-not-log-this-backup-key")
    assert result.returncode != 0
    assert "do-not-log-this-backup-key" not in result.stderr + result.stdout
    result = preflight(**base, SUPABASE_SERVICE_ROLE_KEY="secret")
    assert result.returncode != 0


@pytest.mark.parametrize("port", ["abc", "0", "65536", "999999999999999999999999"])
def test_rejects_invalid_ports(port):
    result = preflight(HERMES_RENDER_EPHEMERAL_TEST="1", HERMES_WEBUI_PASSWORD="strong-test-password", PORT=port)
    assert result.returncode != 0


def test_valid_disposable_settings():
    result = preflight(HERMES_RENDER_EPHEMERAL_TEST="1", HERMES_WEBUI_PASSWORD="strong-test-password", PORT="10000", TELEGRAM_BOT_TOKEN="test-token", TELEGRAM_ALLOWED_USERS="123,456")
    assert result.returncode == 0, result.stderr


def test_experiment_docker_context_excludes_secrets_and_local_state():
    ignore = (ROOT / ".dockerignore").read_text().splitlines()
    assert ".env*" in ignore
    assert ".local" in ignore
    assert ".venv" in ignore
