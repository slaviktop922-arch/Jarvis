-- Private, per-account model library (5 GiB quota).
-- Apply in the Supabase SQL editor for the project used by the Jarvis server.
-- The bucket and metadata table are private; all operations are server-side.

create table if not exists public.cloud_model_files (
    id uuid primary key default gen_random_uuid(),
    owner_id text not null,
    model_id text not null,
    file_name text not null,
    object_path text not null unique,
    size_bytes bigint not null check (size_bytes > 0),
    sha256 text,
    status text not null default 'pending'
        check (status in ('pending', 'ready')),
    created_at timestamptz not null default now(),
    constraint cloud_model_files_owner_model_file_unique
        unique (owner_id, model_id, file_name)
);

create index if not exists cloud_model_files_owner_created_idx
    on public.cloud_model_files (owner_id, created_at desc);

alter table public.cloud_model_files enable row level security;
revoke all on public.cloud_model_files from anon, authenticated;
grant all on public.cloud_model_files to service_role;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
    'private-model-library',
    'private-model-library',
    false,
    5368709120,
    array['application/octet-stream']
)
on conflict (id) do update set
    public = false,
    file_size_limit = 5368709120,
    allowed_mime_types = array['application/octet-stream'];

create or replace function public.reserve_cloud_model_file(
    p_owner_id text,
    p_model_id text,
    p_file_name text,
    p_object_path text,
    p_size_bytes bigint,
    p_sha256 text default null
)
returns uuid
language plpgsql
security definer
set search_path = public
as $$
declare
    reserved_id uuid;
    current_usage bigint;
begin
    if p_owner_id is null or length(p_owner_id) = 0
       or p_size_bytes <= 0 or p_size_bytes > 5368709120 then
        raise exception 'invalid_model_reservation' using errcode = '22023';
    end if;

    -- Serialize reservations per account so two simultaneous downloads
    -- cannot both pass the 5 GiB quota check.
    perform pg_advisory_xact_lock(hashtextextended(p_owner_id, 0));

    if exists (
        select 1 from public.cloud_model_files
        where owner_id = p_owner_id
          and model_id = p_model_id
          and file_name = p_file_name
    ) then
        raise exception 'model_file_already_exists' using errcode = '23505';
    end if;

    select coalesce(sum(size_bytes), 0)
      into current_usage
      from public.cloud_model_files
     where owner_id = p_owner_id
       and status in ('pending', 'ready');

    if current_usage + p_size_bytes > 5368709120 then
        raise exception 'cloud_storage_quota_exceeded' using errcode = 'P0001';
    end if;

    insert into public.cloud_model_files (
        owner_id, model_id, file_name, object_path, size_bytes, sha256, status
    ) values (
        p_owner_id, p_model_id, p_file_name, p_object_path, p_size_bytes, p_sha256, 'pending'
    )
    returning id into reserved_id;

    return reserved_id;
end;
$$;

revoke all on function public.reserve_cloud_model_file(text, text, text, text, bigint, text)
    from public, anon, authenticated;
grant execute on function public.reserve_cloud_model_file(text, text, text, text, bigint, text)
    to service_role;
