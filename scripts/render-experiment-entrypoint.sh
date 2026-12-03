#!/bin/sh
# Disposable experiment only. Never use this image for real data or secrets
# belonging to Supabase: automatic restore and backups are NOT implemented.
set -eu
/bin/sh /opt/hermes-webui/scripts/render-experiment-check.sh
if [ "$(id -u)" != 0 ]; then
    echo 'Refusing to start: the pinned Agent image requires its root initialization phase.' >&2
    exit 1
fi

export HERMES_HOME=/opt/data
export HERMES_WEBUI_STATE_DIR=/opt/data/webui
export HERMES_WEBUI_HOST=0.0.0.0
export HERMES_WEBUI_PORT=${PORT:-8787}
# The official image uses /opt/data; seed a free OpenRouter model only when
# there is no existing config. This is non-secret and intentionally ephemeral.
if [ -L /opt/data/config.yaml ]; then
    echo 'Refusing to start: config.yaml is a symlink.' >&2
    exit 1
fi
if [ ! -e /opt/data/config.yaml ]; then
    umask 077
    cp /opt/hermes-webui/scripts/render-experiment-config.yaml /opt/data/config.yaml
    chown hermes:hermes /opt/data/config.yaml
fi

echo 'WARNING: disposable Render experiment. Supabase backups are NOT enabled; all local state may be lost.' >&2
exec /opt/hermes/docker/entrypoint-dispatch.sh "$@"
