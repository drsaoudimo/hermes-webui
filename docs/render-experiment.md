# Render Docker experiment (not ready for deployment)

This is a **disposable test image**, not a complete Hermes/Supabase deployment.
It is based on the official `nousresearch/hermes-agent:v0.23.5` image and adds
this WebUI without rebuilding or mutating the Agent's sealed virtual environment.
The image has not been built or tested in Docker or on Render. The upstream image
uses s6 to supervise the gateway, and the WebUI is the main foreground command.
Gateway startup and the 512 MiB Render free instance limit still need live tests.
The upstream entrypoint can skip s6 when it is not PID 1; in that environment
supervised gateways are unavailable. Verify Telegram explicitly; do not assume
it works merely because `/health` responds.

**No Supabase restore or backups are integrated.** The container filesystem is
ephemeral; conversations, memory, configuration, uploads and workspace files may
be lost on restart, redeploy or idle spin-down. Do not enter valuable data or
provide Supabase backup secrets to this image. No automated keep-awake job is
configured. A real deployment requires restore-before-start, safe bootstrap of
an empty project, single-writer/fencing, bounded retention, monitored backups,
and secure isolation of backup credentials from Agent shell tools. A periodic
backup alone is not a guarantee of zero data loss.

## Fails closed by default

`scripts/render-experiment-check.sh` requires explicit
`HERMES_RENDER_EPHEMERAL_TEST=1` and a WebUI password at least 12 characters
long. It rejects known Supabase backup secrets because the image does not use
them safely. If a Telegram token is supplied, `TELEGRAM_ALLOWED_USERS` must
contain comma-separated numeric user IDs. A request to `/health` is only a WebUI
health check; it does not prove the Agent, provider, gateway, Telegram or
backup is healthy.

The non-secret model seed uses the OpenRouter `openrouter/free` router only if
no `config.yaml` exists. Free-model availability and tool support can change,
and this default is not tested against OpenRouter here. Any configuration
changes can be lost on restart. Passwords, provider keys and bot tokens belong
in Render's secret environment, never Git or chat. Agent tools execute in the
container and can potentially access secrets or network resources: use only
trusted operators, strong passwords, Telegram allowlists and scoped test
credentials. This experimental container is not a security boundary for
untrusted Agent code.

## Local-only checks

```sh
./scripts/test.sh tests/test_render_experiment.py -q
```

These are shell preflight tests and cannot verify the image build, the live
Agent, networking, Telegram, startup order, Supabase or Render. On a machine
with Docker, build with `docker build -f Dockerfile.render-experiment -t
hermes-render-experiment .` only after reviewing these limitations; do not
publish the image or expose it publicly until integration tests succeed.
