#!/bin/sh
# This is a fail-closed preflight for an ephemeral-only experiment.
set -eu

if [ "${HERMES_RENDER_EPHEMERAL_TEST:-}" != "1" ]; then
    echo 'Refusing to start: this experiment has no persistent backup. Set HERMES_RENDER_EPHEMERAL_TEST=1 only for a disposable test.' >&2
    exit 1
fi
password=${HERMES_WEBUI_PASSWORD:-}
if [ "${#password}" -lt 12 ]; then
    echo 'Refusing to start: set a WebUI password of at least 12 characters.' >&2
    exit 1
fi
case "$password" in *[![:space:]]*) ;; *)
    echo 'Refusing to start: WebUI password must not be blank.' >&2; exit 1 ;;
esac
if [ -n "${HERMES_BACKUP_KEY:-}" ] || [ -n "${SUPABASE_SERVICE_ROLE_KEY:-}" ] || [ -n "${SUPABASE_SECRET_KEY:-}" ]; then
    echo 'Refusing to start: Supabase backup secrets are not supported by this experimental image.' >&2
    exit 1
fi
if [ -n "${TELEGRAM_BOT_TOKEN:-}" ]; then
    allowed=${TELEGRAM_ALLOWED_USERS:-}
    case "$allowed" in ''|*[!0-9,]*)
        echo 'Refusing to start: TELEGRAM_ALLOWED_USERS must contain comma-separated numeric user IDs.' >&2
        exit 1 ;;
    esac
    if ! printf '%s' "$allowed" | grep -Eq '^[0-9]+(,[0-9]+)*$'; then
        echo 'Refusing to start: TELEGRAM_ALLOWED_USERS must contain comma-separated numeric user IDs.' >&2
        exit 1
    fi
fi
port=${PORT:-8787}
case "$port" in ''|*[!0-9]*) echo 'Refusing to start: PORT must be a number.' >&2; exit 1;; esac
if [ "${#port}" -gt 5 ] || [ "$port" -lt 1 ] || [ "$port" -gt 65535 ]; then
    echo 'Refusing to start: PORT is outside the valid range.' >&2
    exit 1
fi
