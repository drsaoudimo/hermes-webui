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
`.env`, `config.yaml`, profile data, attachments, the workspace, WebUI auth
sessions and signing keys, other WebUI settings and any other paths. It does not
preserve browser login across an ephemeral reset. It does not support an external
`HERMES_WEBUI_STATE_DIR`. These exclusions mean it does **not** preserve all
Hermes or WebUI state. Text files and the database are not captured in a single
cross-file transaction. The helper checks for changes while reading individual
non-SQLite files and aborts if it detects one, but concurrent writes can still
produce an inconsistent cross-file snapshot. Symlinks in backed-up paths are
rejected.

Restore stages all files before publishing and attempts to roll back published
roots if a normal write or rename fails. This is **not atomic across roots**:
process termination, power loss or failed rollback can leave a partial restore.
Keep all other processes stopped, inspect and clean a partial destination before
retrying, and never start the Agent or a backup loop after a restore error. This
mechanism does not provide a concurrent-writer lock or protect against hostile
filesystem changes during restore.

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
operator investigation. Before upload, the helper requests an exact catalog count
and refuses new versions at `--max-versions` (default 144, minimum 2). This
preserves existing versions and fails closed if the count cannot be obtained;
it does **not** delete older objects or rows. At a ten-minute interval the
count cap could be reached in about a day, after which no new backups are made.
The cap is not a byte quota: large snapshots or orphan objects can exhaust
Storage earlier, and concurrent writers can race past it. Operators must
monitor failures and investigate storage consumption. There is **no automatic
cleanup** and no periodic loop in this catalog prototype. A concurrency-safe
retention strategy and a real restore test are required before automation.
A catalog row timestamp is a commit time, not proof of cross-file consistency
or the time the last user message was saved.

The legacy `render_state_backup.py` helper uses one overwrite-in-place object;
its `loop` action is for isolated experiments only. Do not run it alongside the
versioned prototype or against a shared production home.

`scripts/render_backup_lifecycle.py` is an **offline-only** orchestration
prototype: it tests restore-before-backup, explicit empty-state bootstrap, and
a ten-minute wait between attempts. It is not connected to Docker or Render.
Its writer-guard interface is not an implementation of a lease: checking before
upload does not fence the later catalog publication. A real deployment needs a
server-side atomic lease/fencing design, secure credential handling, retention,
monitoring and live integration tests before this loop may be enabled. A failed
post-restore guard check can leave restored files on disk, which must not be
used until the operator resolves the failure.

The currently provisioned catalog on the test project inherited additional
`service_role` privileges (including update and delete) from Supabase defaults,
despite the original script's intended SELECT/INSERT grant. The local SQL now
explicitly revokes those default privileges before granting the desired ones;
this does not retroactively change the existing project. Treat the service-role
key as having broad access regardless of these table grants.

`scripts/sql/hermes_snapshot_writer_fencing.sql` and
`scripts/supabase_writer_lease.py` are a **draft**, not installed or wired to
this prototype. The SQL acquires a short-lived database lease and checks a
monotonic generation while atomically publishing catalog metadata. It revokes
direct service-role catalog insertion, so installing it would break the
existing unfenced CLI. The draft functions were tested sequentially in a
rolled-back, isolated schema on Supabase Postgres: acquiring, renewal, expiry,
stale publication, release and the version cap behaved as expected. This is
A separate two-client acquisition test on Supabase used simultaneous requests:
one acquired the temporary lease and the other was rejected; the temporary
schema was removed afterward. This does not test concurrent publication,
PostgREST RPC or failure during shutdown. Do not apply the draft to
the existing project before those tests and the supervisor are ready. It also does not stop a
stale Agent from responding or writing its local filesystem; Render needs a
supervisor that stops the Agent when lease renewal becomes uncertain. The
service-role key can still exercise privileged operations and must not be
regarded as a defense against a malicious Agent. Failed uploads or ambiguous
publication can leave Storage objects behind.

`scripts/render_backup_supervisor.py` is another **unwired** prototype. In local
process tests it starts a child only after the supplied restore callback
succeeds, renews a lease independently of backup work, and stops the child's
process group if renewal fails or a conservative local deadline elapses. It
must run as the lifetime owner of the container for daemon threads and escaped
processes to be terminated on exit; stopping a process group alone does not
stop descendants that create a new session. A frozen or suspended container
can resume its Agent before the supervisor runs, so catalog fencing remains
necessary and this is not a strict guarantee against all stale Agent activity.

The pinned Agent image's dispatcher uses s6 `/init` only when it is PID 1; when
wrapped by another supervisor it falls back to direct bootstrap and explicitly
says supervised services are unavailable. Therefore **do not put the draft
supervisor in front of that dispatcher**: doing so can silently disable the
Telegram gateway. `scripts/render_s6_guard.py` and the layout in
`scripts/render-s6-candidate/` are an uninstalled s6-compatible candidate: they
keep `/init` as PID 1 and propose gating upstream services on a restore-ready
notification. They refuse an empty catalog and do not bootstrap it. A separate,
explicit blank-state bootstrap prototype checks for a private empty bucket and
empty catalog, uploads and verifies an encrypted blank memory, and records the
first snapshot and permanent initialized marker in one fenced SQL transaction.
After initialization, a catalog that unexpectedly becomes empty is treated as an
error, not a reason to publish a new first snapshot. This does not import any existing Render state. A lost response may leave an
orphan object or a completed commit; inspect before any retry. The SQL was
exercised sequentially against mock Storage metadata in a rolled-back temporary
Supabase schema, not via real Storage/PostgREST or concurrent transactions.
The s6 integration, shutdown and gateway behavior have not been tested in Docker;
follow the candidate README's explicit fail-closed settings and test plan
before considering installation. A separate `Dockerfile.render-backup-candidate`
and explicit interactive blank-state bootstrap script are drafted, but neither
has been run in Docker or against the real catalog/Storage flow. The current
image and Render are unchanged.

The draft lease module also contains an **unwired** rolling retention prototype.
It downloads and compares a newly uploaded object before catalog publication,
then removes only the oldest catalog entry above the retention count under the
lease and deletes its exact Storage object after a confirmed RPC response. At
least two versions remain. Ambiguous catalog responses, failed deletes or a
crash can leave unindexed objects, which require monitoring and manual review.
The version-count limit is not a byte quota; free Storage can fill sooner.
The prune SQL passed a sequential rollback-only test in a separate temporary
Supabase schema; it has not been tested with concurrent transactions or real
Storage deletion. It must not be enabled until those tests and recovery paths
are validated. This draft does not change retention in the running service.

## Isolated live Storage smoke test (manual only)

`scripts/supabase_storage_smoke.py` exercises encrypted upload, download,
restore and deletion with **synthetic data only**. The optional
`scripts/supabase_storage_smoke_interactive.py` reads the test key privately
without echo on a trusted operator-controlled computer. It requires an explicitly
separate disposable bucket whose name ends in `-test`, and a private environment
with `HERMES_SUPABASE_SMOKE_TEST=1`, `SUPABASE_URL`, `SUPABASE_TEST_BUCKET`, and
`SUPABASE_SERVICE_ROLE_KEY`. It generates a temporary encryption key; do not use
real state or real backup keys. Run it only on a trusted operator-controlled
computer able to reach Supabase, **not** in the Agent container. Keep service
credentials out of chat, shell history, Git and logs. A failed or ambiguous upload
or deletion may leave an encrypted test object in the test bucket; inspect it
manually. The test does not exercise the catalog, retention, Render or any real
conversation and does not activate backups. Never create a public privileged
endpoint just to run it.

`scripts/supabase_catalog_smoke_interactive.py` additionally tests encrypted
synthetic Storage upload, catalog insertion and lookup, restore, and targeted
cleanup using only the separate `hermes_snapshot_catalog_smoke_test` table and a
bucket ending in `-test`. A live run on the test project succeeded: synthetic
objects and metadata were uploaded, read, restored and removed, and both test
stores were verified empty afterward. It is a manual isolated test, not a test
of fenced leases, retention, Docker or Render. An ambiguous insertion or cleanup can leave
test-only artifacts; do not retry before inspecting the test table and bucket.

Automated local tests: `./scripts/test.sh tests/test_render_state_backup.py
 tests/test_render_state_backup_storage.py tests/test_supabase_snapshot_catalog.py
 tests/test_supabase_storage_smoke.py -q`.
They do not exercise a real Supabase account or Render Docker environment.
