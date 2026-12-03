#!/bin/sh
# Disposable s6 wiring probe. Start with a clean environment so an accidental
# deployment with real credentials cannot pass them to the synthetic process.
set -eu
case "${S6_TEST_MODE:-success}" in success|fail-before|fail-after) ;; *) echo 'Invalid test mode' >&2; exit 1;; esac
exec env -i \
    PATH=/command:/opt/hermes/bin:/opt/hermes/.venv/bin:/opt/data/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    PORT="${PORT:-10000}" \
    S6_TEST_MODE="${S6_TEST_MODE:-success}" \
    HERMES_S6_BACKUP_CANDIDATE=1 \
    HERMES_WEBUI_PASSWORD=synthetic-test-password \
    HERMES_BACKUP_KEY=synthetic-not-a-key \
    SUPABASE_SERVICE_ROLE_KEY=synthetic-not-a-key \
    SUPABASE_URL=https://synthetic.supabase.co \
    SUPABASE_BUCKET=synthetic-test \
    PYTHONPATH=/opt/webui-extra \
    HERMES_WEBUI_AGENT_DIR=/opt/hermes \
    HERMES_DISABLE_LAZY_INSTALLS=1 \
    HERMES_WEBUI_AUTO_INSTALL=0 \
    HERMES_GATEWAY_BOOTSTRAP_STATE=running \
    /bin/sh /opt/hermes-webui/scripts/render-backup-candidate-entrypoint.sh "$@"
