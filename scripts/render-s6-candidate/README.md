# Uninstalled s6 integration candidate

These files are **not copied by the currently deployed Dockerfile**. A separate
`Dockerfile.render-backup-candidate` assembles this untested candidate, but it
has not been built or run. Do not deploy it with real data yet. `render_s6_guard.py` refuses an empty catalog; bootstrap is a
separate explicit operation, never an automatic startup fallback. A draft
blank-state bootstrap exists but still needs recovery tooling and real Storage
and RPC integration tests. The real Supabase fencing SQL is not installed, and
the guard has not been run under s6.

The intended design retains upstream `/init` as PID 1. The s6-rc longrun
`hermes-backup-guard` acquires a fenced lease, restores, and sends a readiness
notification on fd 3. All three upstream services depend on that notification;
the main WebUI command must also wait for all user services to be ready. If the
guard exits, its `finish` script requests whole-container shutdown and prevents
supervisor restart. During shutdown the lease is intentionally not released:
its expiry gives the container time to stop the other processes. An unclean
restart therefore may take at least the 120-second lease period.

Mandatory integration settings and verification:

- The candidate entrypoint checks root and PID 1 so the upstream non-PID-1
  fallback should not be used; this check has not been tested in Docker.
- The entrypoint forces `S6_BEHAVIOUR_IF_STAGE2_FAILS=2` (the default 0 can
  continue even if a readiness service fails) and sets a bounded
  `S6_CMD_WAIT_FOR_SERVICES_MAXTIME`. Test fail-closed startup and `finish`.
- Check that `01-hermes-setup` precedes the guard and that `02-reconcile-profiles`
  cannot start a gateway before the guard. The stage2 hook creates an empty
  `memories` directory, which the candidate removes only if empty; nonempty
  existing local state fails closed. Restore and process ownership must work as
  the unprivileged `hermes` user.
- Confirm that the main CMD does not start early, and that a readiness/renewal
  failure stops CMD, all gateway processes, and any escaped child processes
  before another instance can take the lease. Test crashes, SIGSTOP/SIGCONT,
  delayed networks, s6 shutdown and overlapping deployments. A process frozen
  by its host can resume after lease expiry before a supervisor gets CPU; DB
  fencing prevents stale catalog commits, not all stale Agent activity.
- A guard change disables future backups after any backup failure
  (which may represent an ambiguous commit) and continues lease renewal instead
  of retrying or immediately discarding unbacked local state. Operators must
  monitor logs and investigate; there is no automatic recovery or alerting, and
  additional changes remain unbacked. This has not been tested under s6.
- Test bootstrap, recovery, rotation, quota exhaustion, permissions and real
  Supabase upload/restore in an isolated environment. Orphan objects must be
  monitored manually. Do not assume one version count equates to a byte quota.
- The requested ordinary environment variables can expose privileged Supabase
  and encryption keys to the Agent and its tools. This is not key isolation.

The source tree is merely a template to overlay onto the pinned upstream
`s6-rc.d` tree. The static layout tests do not demonstrate that s6 compiled,
that readiness gates the WebUI, or that `halt` terminates all services.

On a machine with Docker, `python3 scripts/test_render_candidate_docker.py`
builds the candidate locally and runs three disposable containers with no
network, no real keys, and a fake guard in place of the backup implementation.
It checks that the CMD cannot run before the simulated restore marker, that a
pre-readiness failure prevents the CMD from starting, and that a guard failure
after readiness stops the container. It deletes the containers and their
anonymous volumes; the locally built image remains. This does not test real
Supabase, the actual guard logic, a real WebUI/gateway, descendants, or Render.
Until run successfully, this is only a test harness, not proof of s6 behavior.

`Dockerfile.render-s6-test` is a separate disposable Render probe using the
same candidate layers but a fake guard and an HTTP marker server in place of
Hermes WebUI. Its entrypoint discards the incoming environment, so no real keys
or Telegram token should be supplied. Deploy it only as a **separate** test
service; never change the existing service's Dockerfile to it. A first Render
run with a synthetic guard showed readiness before the synthetic CMD and s6
user-service starts. A second Render run with `fail-before` showed s6 stopping
the container with status 1 before the synthetic CMD or user services started.
A subsequent `fail-after` deployment of commit d272d5d showed fake readiness,
CMD startup, guard exit and s6 requesting shutdown. However, `profile-gateways`
was still stopping and a Gateway Starting message appeared about 40 seconds
later; the provided logs do not establish which instance produced each message
or show container exit. Treat shutdown as unsafe and unresolved: do not deploy
the real candidate. On Render, commit c48e7e3 used a random marker to confirm
that the same synthetic CMD stayed alive at least 41 seconds after its guard
exited, with no CMD termination signal in the supplied log; the gateway-start
message also appeared after shutdown had begun. Container termination was not
shown in the supplied logs. The lease/supervisor timing budgets only 45
seconds of the nominal lease after the local deadline, so this observed delay
is unacceptable as a safety basis; investigate and test bounded termination
of the CMD and nested supervisors before any real deployment. A separate
`Dockerfile.render-s6-managed-test` prototype places the synthetic HTTP server
under s6 with a bounded stop timeout instead of using it as the main CMD. On
Render commit 6e4a9c4 this also failed: s6 reported `render-test-web: stopping`
and then timed out after 15 seconds, while the same synthetic HTTP process
continued to log liveness for at least 56 seconds after guard exit without a
termination signal. Adding a timeout alone therefore is not a working fix.
The reason remains unconfirmed. A local-only probe update reports allowlisted
process IDs, UIDs, effective capabilities and s6 service status to investigate
supervisor state and signal permissions; it has not been deployed. This probe does not change the real
candidate, kill or fence escaped descendants, or prove the nested gateway and
container stop safely.
A previous
`fail-after` attempt appeared to stall at
`FAKE_GUARD_START` without further logs. These runs also showed gateway
registration during cont-init before readiness (the nested supervisor starts
afterward), so they do not prove no other gateway process can escape early. An
earlier probe's sanitized PATH omitted the Hermes executable and caused gateway
start errors; the newer probe restored the image's executable paths. It supports
`S6_TEST_MODE=success` (default), `fail-before`, and `fail-after`. The last two
intentionally exit and may cause repeated restarts. The probe uses synthetic
state, and its outcomes cannot prove actual backup or gateway functionality.
Suspend or delete the test service after use to avoid consuming free hours.
