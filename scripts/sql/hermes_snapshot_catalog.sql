-- Optional experimental catalog for scripts/supabase_snapshot_catalog.py.
-- Apply once to a dedicated Supabase test project; it intentionally fails if
-- the table already exists, rather than silently accepting a different schema.
begin;

create table public.hermes_snapshot_catalog (
    snapshot_id text primary key check (snapshot_id ~ '^[0-9a-f]{32}$'),
    created_at timestamptz not null default now(),
    size_bytes integer not null check (size_bytes between 1 and 33554432),
    sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$')
);
create index hermes_snapshot_catalog_latest_idx
    on public.hermes_snapshot_catalog (created_at desc, snapshot_id desc);

-- No policies for anon/authenticated: neither role can read or write metadata.
-- Only the server-side service role receives access. Never put its key in a
-- browser or expose it through the agent's command-execution environment.
alter table public.hermes_snapshot_catalog enable row level security;
-- Supabase default privileges can grant additional rights to service_role;
-- remove those too before granting only the intended privileges.
revoke all on table public.hermes_snapshot_catalog from public, anon, authenticated, service_role;
grant select, insert on table public.hermes_snapshot_catalog to service_role;

commit;
