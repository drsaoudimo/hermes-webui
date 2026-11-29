# Experimental Supabase snapshot building block

This is **not a completed Render deployment**. The helper is not wired into
Docker, Render, WebUI, or the Telegram gateway; no automatic restore or backup
runs unless an operator explicitly starts it. Integration must restore before
starting either Hermes process and must stop on restore failure. In particular,
never start a backup loop against an empty home after a failed download: that
could replace the only remote copy. Do not use this as a production backup.

The helper stores one encrypted snapshot in a **private Supabase Storage
bucket**, not in the project's Postgres tables. It takes a consistent SQLite
online backup of the default profile's `state.db`, and copies
`memories/` and `webui/sessions/` under the supplied Hermes home. It excludes
`.env`, `config.yaml`, profile data, attachments, the workspace, other WebUI
settings and any other paths. It does not support an external
`HERMES_WEBUI_STATE_DIR`. These exclusions mean it does **not** preserve all
Hermes or WebUI state. Text files and the database are not captured in a single
cross-file transaction. The helper checks for changes while reading individual
non-SQLite files and aborts if it detects one, but concurrent writes can still
produce an inconsistent cross-file snapshot. Symlinks in backed-up paths are
rejected.

Snapshots are authenticated and encrypted locally with Fernet before upload;
conversations can still contain sensitive information. `HERMES_BACKUP_KEY`
must be securely retained outside Render as well: losing it makes old snapshots
unrecoverable. Never commit keys or expose them in browser code. A Supabase
service-role key has broad project privileges and bypasses row-level security;
use a dedicated project, treat the key as a password, and do not let untrusted
agent tools access it. The proposed combined-process Docker deployment needs a
separate security review before any real credentials are supplied.

## Operator prerequisites (for a future integration)

1. Create a free Supabase project and a **private** Storage bucket. The bucket
   must already exist. Use only a dedicated test project until validated.
2. Provide `SUPABASE_URL` (the HTTPS project URL), `SUPABASE_BUCKET`,
   `SUPABASE_SERVICE_ROLE_KEY`, and a Fernet key in `HERMES_BACKUP_KEY` as
   secret environment variables. Generate a Fernet key privately with
   `python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'`;
   do not paste it into chat or Git. The Python environment needs the existing
   `cryptography` dependency from `requirements.txt`.
3. For isolated local testing only, use `python scripts/render_state_backup.py
   backup --home /path/to/test-home` to upload and `python
   scripts/render_state_backup.py restore --home /path/to/empty-test-home` to
   restore. Restore requires the selected destination paths not to exist; stop
   all Hermes processes before restoring. The helper never treats a missing or
   inaccessible object as a successful restore. A new empty bucket must be
   bootstrapped deliberately by an operator, not through a failed restore.
4. `loop --home /path/to/test-home --interval 300` uploads every five minutes
   after the preceding upload finishes. It logs success or failure, retries
   after failure, and requires external monitoring. Stop it before restore.

The helper refuses empty snapshots and limits uncompressed data to 16 MiB to
avoid exhausting a small instance. The single remote object is overwritten on
each successful upload; it provides no history or rollback. Only one writer
may use a bucket/object: concurrent or overlapping deployments can overwrite
newer data with older data. Backup runs and downloads can fail, take longer than
the interval, or be interrupted. Five minutes is not a maximum recovery point
objective. A smaller interval does not keep Render awake; its idle timer is
based on inbound traffic. Supabase free projects can also pause. Neither this
helper nor these free services guarantee availability or zero data loss.

## Experimental version history using the database

`scripts/supabase_snapshot_catalog.py` is a separate manual-only prototype:
store each snapshot at a new UUID-based path in Storage, then record its ID,
encrypted size, SHA-256 and server timestamp in the Postgres table defined by
`scripts/sql/hermes_snapshot_catalog.sql`. The table contains no plaintext
conversation, but metadata is still sensitive. A restore selects the newest
catalogued object, checks its size and hash, then decrypts it. Failed uploads
are never catalogued. If catalog publication fails or has an ambiguous response,
the uploaded object is deliberately left in Storage; deleting it could destroy
a successfully committed backup. Previously catalogued objects are untouched.

**Use only with a dedicated test project; do not use this with valuable data
yet.** The SQL schema can be provisioned independently of the backup helper,
but the complete upload/restore flow has not been tested against a live Supabase
project. It uses a high-privilege service-role secret. Secure credential
isolation, bootstrap, restore-on-start and failure handling remain unfinished.
The SQL creates a new table, enables RLS and revokes anon/authenticated access;
it intentionally refuses to run if the table already exists. It does not
configure Storage policies, which still requires a private bucket and
server-only credentials. No changes are made to Supabase automatically.

This prototype supports one writer only. Render may overlap deployments, so
single-writer exclusion/fencing must be implemented before automated deployment.
Objects and metadata are not one transaction; unlisted orphan objects may need
operator investigation. The helper retains every version and has **no automatic
cleanup**: frequent backups can quickly exhaust the free Storage quota. For
that reason the catalog prototype deliberately has no periodic loop. A safe
retention strategy and a restore test are required before enabling five-minute
backups. A catalog row timestamp is a commit time, not proof of cross-file
consistency or the time the last user message was saved.

The legacy `render_state_backup.py` helper uses one overwrite-in-place object;
its `loop` action is for isolated experiments only. Do not run it alongside the
versioned prototype or against a shared production home.

Automated local tests: `./scripts/test.sh tests/test_render_state_backup.py
 tests/test_render_state_backup_storage.py tests/test_supabase_snapshot_catalog.py -q`.
They do not exercise a real Supabase account or Render Docker environment.
