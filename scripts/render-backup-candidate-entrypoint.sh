#!/bin/sh
# UNTESTED CANDIDATE, separate from the currently deployed image.
set -eu
/bin/sh /opt/hermes-webui/scripts/render-backup-candidate-check.sh
if [ "$$" -ne 1 ] || [ "$(id -u)" -ne 0 ]; then
    echo 'Refusing to start: s6 must run as root and PID 1.' >&2
    exit 1
fi
# Reuse the existing password, Telegram and port validation without exposing
# backup secrets to the disposable image's deliberate secret rejection.
(
    unset HERMES_BACKUP_KEY SUPABASE_SERVICE_ROLE_KEY SUPABASE_SECRET_KEY
    HERMES_RENDER_EPHEMERAL_TEST=1
    export HERMES_RENDER_EPHEMERAL_TEST
    /bin/sh /opt/hermes-webui/scripts/render-experiment-check.sh
)
export HERMES_HOME=/opt/data
export HERMES_WEBUI_STATE_DIR=/opt/data/webui
export HERMES_WEBUI_HOST=0.0.0.0
export HERMES_WEBUI_PORT=${PORT:-8787}
# s6's default (0) can run the CMD even after initialization fails.
export S6_BEHAVIOUR_IF_STAGE2_FAILS=2
export S6_CMD_WAIT_FOR_SERVICES_MAXTIME=180000
if [ -L /opt/data/config.yaml ]; then
    echo 'Refusing to start: config.yaml is a symlink.' >&2
    exit 1
fi
if [ ! -e /opt/data/config.yaml ]; then
    umask 077
    cp /opt/hermes-webui/scripts/render-experiment-config.yaml /opt/data/config.yaml
    chown hermes:hermes /opt/data/config.yaml
fi
echo 'WARNING: unvalidated backup candidate; do not use with valuable data.' >&2
exec /opt/hermes/docker/entrypoint-dispatch.sh "$@"
