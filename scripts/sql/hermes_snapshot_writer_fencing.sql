-- DRAFT ONLY: do not apply to a live project without isolated integration tests.
-- Requires hermes_snapshot_catalog.sql. Applying this revokes direct service
-- role inserts and breaks the existing unfenced manual catalog helper.
-- This fences catalog publication, not Agent writes or Storage uploads.
begin;

create table public.hermes_snapshot_writer_lease (
    singleton boolean primary key default true check (singleton),
    holder uuid,
    generation bigint not null default 0 check (generation >= 0),
    expires_at timestamptz not null default '-infinity'::timestamptz
);
insert into public.hermes_snapshot_writer_lease (singleton) values (true);
alter table public.hermes_snapshot_writer_lease enable row level security;
revoke all on public.hermes_snapshot_writer_lease from public, anon, authenticated, service_role;
-- Supabase default privileges may grant more than INSERT. Grant only reads;
-- all writes must go through the fenced SECURITY DEFINER function below.
revoke all on public.hermes_snapshot_catalog from service_role;
grant select on public.hermes_snapshot_catalog to service_role;

-- A fresh installation must not silently adopt existing catalog data. There is
-- intentionally no automatic recovery if this marker or catalog is deleted.
do $$ begin
    if exists (select 1 from public.hermes_snapshot_catalog) then
        raise exception 'bootstrap migration requires an empty catalog';
    end if;
end $$;
create table public.hermes_snapshot_bootstrap (
    singleton boolean primary key default true check (singleton),
    bucket_id text,
    initialized boolean not null default false,
    check ((initialized and bucket_id is not null) or (not initialized and bucket_id is null))
);
insert into public.hermes_snapshot_bootstrap (singleton) values (true);
alter table public.hermes_snapshot_bootstrap enable row level security;
revoke all on public.hermes_snapshot_bootstrap from public, anon, authenticated, service_role;

-- Only an expired lease can be acquired. Each acquisition gets a new fencing
-- generation. clock_timestamp, unlike now(), keeps advancing during a request.
create function public.hermes_snapshot_lease_acquire(p_holder uuid)
returns bigint language plpgsql security definer set search_path = pg_catalog as $$
declare v_generation bigint;
begin
    if p_holder is null then raise exception 'invalid holder'; end if;
    update public.hermes_snapshot_writer_lease
       set holder = p_holder, generation = generation + 1,
           expires_at = clock_timestamp() + interval '120 seconds'
     where singleton = true and expires_at <= clock_timestamp()
     returning generation into v_generation;
    if v_generation is null then raise exception 'writer lease unavailable'; end if;
    return v_generation;
end;
$$;

-- A timed-out or replaced lease is never resurrected by a delayed renewal.
create function public.hermes_snapshot_lease_renew(p_holder uuid, p_generation bigint)
returns boolean language plpgsql security definer set search_path = pg_catalog as $$
begin
    update public.hermes_snapshot_writer_lease
       set expires_at = clock_timestamp() + interval '120 seconds'
     where singleton = true and holder = p_holder and generation = p_generation
       and expires_at > clock_timestamp();
    return found;
end;
$$;

create function public.hermes_snapshot_lease_release(p_holder uuid, p_generation bigint)
returns boolean language plpgsql security definer set search_path = pg_catalog as $$
begin
    update public.hermes_snapshot_writer_lease
       set holder = null, expires_at = '-infinity'::timestamptz
     where singleton = true and holder = p_holder and generation = p_generation
       and expires_at > clock_timestamp();
    return found;
end;
$$;

-- A missing marker or a bucket mismatch is an error, never an invitation to
-- initialize. Operators must invoke bootstrap separately, not via startup env.
create function public.hermes_snapshot_is_initialized(p_bucket text)
returns boolean language plpgsql security definer set search_path = pg_catalog as $$
declare v_marker public.hermes_snapshot_bootstrap%rowtype;
begin
    select * into v_marker from public.hermes_snapshot_bootstrap where singleton = true;
    if not found or p_bucket is null then raise exception 'bootstrap marker unavailable'; end if;
    if v_marker.initialized and (v_marker.bucket_id <> p_bucket or not exists (
        select 1 from storage.buckets where id = p_bucket and public = false
    )) then
        raise exception 'backup bucket does not match or is not private';
    end if;
    return v_marker.initialized;
end;
$$;

-- Check preconditions before uploading the first object. This alone reserves
-- nothing: the final bootstrap transaction rechecks every precondition.
create function public.hermes_snapshot_bootstrap_check(p_holder uuid, p_generation bigint, p_bucket text)
returns boolean language plpgsql security definer set search_path = pg_catalog as $$
declare v_lease public.hermes_snapshot_writer_lease%rowtype;
begin
    select * into v_lease from public.hermes_snapshot_writer_lease where singleton = true for update;
    if not found or p_holder is null or p_generation is null
       or v_lease.holder is distinct from p_holder or v_lease.generation <> p_generation
       or v_lease.expires_at <= clock_timestamp() then raise exception 'writer lease lost'; end if;
    if p_bucket is null or not exists (select 1 from storage.buckets where id = p_bucket and public = false)
       or not exists (select 1 from public.hermes_snapshot_bootstrap where singleton = true and initialized = false)
       or exists (select 1 from public.hermes_snapshot_catalog)
       or exists (select 1 from storage.objects where bucket_id = p_bucket) then
        raise exception 'bootstrap preconditions failed';
    end if;
    return true;
end;
$$;

-- The initial catalog row and initialized marker commit together. Require a
-- private bucket with exactly the uploaded object; ambiguous commits and
-- orphan objects are handled by operator review, never automatic deletion.
create function public.hermes_snapshot_bootstrap_publish(
    p_holder uuid, p_generation bigint, p_bucket text,
    p_snapshot_id text, p_size_bytes integer, p_sha256 text
) returns void language plpgsql security definer set search_path = pg_catalog as $$
declare v_lease public.hermes_snapshot_writer_lease%rowtype;
begin
    select * into v_lease from public.hermes_snapshot_writer_lease where singleton = true for update;
    if not found or p_holder is null or p_generation is null
       or v_lease.holder is distinct from p_holder or v_lease.generation <> p_generation
       or v_lease.expires_at <= clock_timestamp() then raise exception 'writer lease lost'; end if;
    if p_bucket is null or p_snapshot_id is null or p_snapshot_id !~ '^[0-9a-f]{32}$'
       or not exists (select 1 from storage.buckets where id = p_bucket and public = false)
       or not exists (select 1 from public.hermes_snapshot_bootstrap where singleton = true and initialized = false)
       or exists (select 1 from public.hermes_snapshot_catalog)
       or (select count(*) from storage.objects where bucket_id = p_bucket) <> 1
       or not exists (select 1 from storage.objects where bucket_id = p_bucket and name = 'snapshots/' || p_snapshot_id || '.fernet') then
        raise exception 'bootstrap preconditions failed';
    end if;
    insert into public.hermes_snapshot_catalog (snapshot_id, size_bytes, sha256)
        values (p_snapshot_id, p_size_bytes, p_sha256);
    update public.hermes_snapshot_bootstrap set bucket_id = p_bucket, initialized = true where singleton = true;
end;
$$;

-- The row lock serializes publication with lease acquisition/renewal. The
-- generation and expiry are verified inside the same transaction as INSERT.
-- Failed/ambiguous RPCs can leave Storage orphans and require investigation.
create function public.hermes_snapshot_publish(
    p_holder uuid, p_generation bigint, p_bucket text, p_snapshot_id text,
    p_size_bytes integer, p_sha256 text, p_max_versions integer
) returns void language plpgsql security definer set search_path = pg_catalog as $$
declare v_lease public.hermes_snapshot_writer_lease%rowtype;
begin
    if p_max_versions is null or p_max_versions < 2 or p_max_versions > 1440 then
        raise exception 'invalid version limit';
    end if;
    select * into v_lease from public.hermes_snapshot_writer_lease
     where singleton = true for update;
    if not found or p_holder is null or p_generation is null
       or v_lease.holder is distinct from p_holder
       or v_lease.generation <> p_generation
       or v_lease.expires_at <= clock_timestamp() then
        raise exception 'writer lease lost';
    end if;
    if p_bucket is null or not exists (select 1 from public.hermes_snapshot_bootstrap
                                       where singleton = true and initialized and bucket_id = p_bucket)
       or not exists (select 1 from storage.buckets where id = p_bucket and public = false) then
        raise exception 'backup not initialized for bucket';
    end if;
    -- An initialized catalog becoming empty is data loss, not first boot.
    -- Bootstrap is the only operation allowed to publish its first row.
    if not exists (select 1 from public.hermes_snapshot_catalog) then
        raise exception 'initialized catalog unexpectedly empty';
    end if;
    if (select count(*) from public.hermes_snapshot_catalog) >= p_max_versions then
        raise exception 'snapshot version limit reached';
    end if;
    insert into public.hermes_snapshot_catalog (snapshot_id, size_bytes, sha256)
        values (p_snapshot_id, p_size_bytes, p_sha256);
end;
$$;

-- Remove only the oldest metadata after a successful newer publication, while
-- keeping at least two catalogued versions. The caller may delete the matching
-- Storage object only after receiving this confirmed ID. RPC ambiguity leaves
-- an orphan rather than risking deletion of a still-catalogued snapshot.
create function public.hermes_snapshot_prune_oldest(
    p_holder uuid, p_generation bigint, p_bucket text, p_retain integer
) returns text language plpgsql security definer set search_path = pg_catalog as $$
declare v_lease public.hermes_snapshot_writer_lease%rowtype; v_id text;
begin
    if p_retain is null or p_retain < 2 or p_retain > 1440 then
        raise exception 'invalid retention count';
    end if;
    select * into v_lease from public.hermes_snapshot_writer_lease
     where singleton = true for update;
    if not found or p_holder is null or p_generation is null
       or v_lease.holder is distinct from p_holder
       or v_lease.generation <> p_generation
       or v_lease.expires_at <= clock_timestamp() then
        raise exception 'writer lease lost';
    end if;
    if p_bucket is null or not exists (select 1 from public.hermes_snapshot_bootstrap
                                       where singleton = true and initialized and bucket_id = p_bucket)
       or not exists (select 1 from storage.buckets where id = p_bucket and public = false) then
        raise exception 'backup not initialized for bucket';
    end if;
    if (select count(*) from public.hermes_snapshot_catalog) <= p_retain then
        return null;
    end if;
    select snapshot_id into v_id from public.hermes_snapshot_catalog
     order by created_at asc, snapshot_id asc limit 1;
    delete from public.hermes_snapshot_catalog where snapshot_id = v_id;
    return v_id;
end;
$$;

revoke all on function public.hermes_snapshot_is_initialized(text) from public, anon, authenticated;
revoke all on function public.hermes_snapshot_bootstrap_check(uuid, bigint, text) from public, anon, authenticated;
revoke all on function public.hermes_snapshot_bootstrap_publish(uuid, bigint, text, text, integer, text) from public, anon, authenticated;
grant execute on function public.hermes_snapshot_is_initialized(text) to service_role;
grant execute on function public.hermes_snapshot_bootstrap_check(uuid, bigint, text) to service_role;
grant execute on function public.hermes_snapshot_bootstrap_publish(uuid, bigint, text, text, integer, text) to service_role;
revoke all on function public.hermes_snapshot_prune_oldest(uuid, bigint, text, integer) from public, anon, authenticated;
grant execute on function public.hermes_snapshot_prune_oldest(uuid, bigint, text, integer) to service_role;
revoke all on function public.hermes_snapshot_lease_acquire(uuid) from public, anon, authenticated;
revoke all on function public.hermes_snapshot_lease_renew(uuid, bigint) from public, anon, authenticated;
revoke all on function public.hermes_snapshot_lease_release(uuid, bigint) from public, anon, authenticated;
revoke all on function public.hermes_snapshot_publish(uuid, bigint, text, text, integer, text, integer) from public, anon, authenticated;
grant execute on function public.hermes_snapshot_lease_acquire(uuid) to service_role;
grant execute on function public.hermes_snapshot_lease_renew(uuid, bigint) to service_role;
grant execute on function public.hermes_snapshot_lease_release(uuid, bigint) to service_role;
grant execute on function public.hermes_snapshot_publish(uuid, bigint, text, text, integer, text, integer) to service_role;
commit;
