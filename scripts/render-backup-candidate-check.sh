#!/bin/sh
# Validate non-secret settings while allowing the explicitly requested env keys.
set -eu
if [ "${HERMES_S6_BACKUP_CANDIDATE:-}" != 1 ]; then
    echo 'Refusing to start: backup candidate requires explicit opt-in.' >&2
    exit 1
fi
[ -n "${HERMES_BACKUP_KEY:-}" ] || { echo 'Refusing to start: HERMES_BACKUP_KEY is required.' >&2; exit 1; }
[ -n "${SUPABASE_SERVICE_ROLE_KEY:-}" ] || { echo 'Refusing to start: SUPABASE_SERVICE_ROLE_KEY is required.' >&2; exit 1; }
[ -n "${SUPABASE_URL:-}" ] || { echo 'Refusing to start: SUPABASE_URL is required.' >&2; exit 1; }
[ -n "${SUPABASE_BUCKET:-}" ] || { echo 'Refusing to start: SUPABASE_BUCKET is required.' >&2; exit 1; }
