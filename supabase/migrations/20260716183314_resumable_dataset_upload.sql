alter table public.dataset_versions
  add column upload_key text,
  add column upload_status text not null default 'uploaded'
    check (upload_status in ('pending', 'cancelling', 'uploaded', 'cancelled')),
  add column ingestion_claimed_at timestamptz,
  add column ingestion_dispatched_at timestamptz;

create unique index concurrently dataset_versions_upload_key_idx
  on public.dataset_versions(upload_key)
  where upload_key is not null;

create or replace function public.create_dataset_upload_intent(
  p_user_id uuid,
  p_workspace_id uuid,
  p_project_id uuid,
  p_name text,
  p_source_filename text,
  p_source_format text,
  p_size_bytes bigint,
  p_upload_key text
)
returns table(
  version_id uuid,
  dataset_id uuid,
  upload_path text,
  source_format text,
  status text
)
language plpgsql
security definer
set search_path = ''
as $$
declare
  created_dataset_id uuid := gen_random_uuid();
  created_version_id uuid := gen_random_uuid();
  existing_version_id uuid;
  existing_dataset_id uuid;
  existing_upload_path text;
  existing_source_format text;
  existing_status text;
  existing_upload_status text;
  existing_claimed_at timestamptz;
  existing_name text;
  existing_source_filename text;
  existing_size_bytes bigint;
  member_role text;
  safe_slug text;
begin
  if p_source_format not in ('csv', 'parquet')
    or p_size_bytes <= 0
    or length(trim(p_name)) = 0
    or length(p_upload_key) < 16 then
    raise exception 'Invalid dataset upload request' using errcode = '22023';
  end if;

  select workspace_members.role into member_role
  from public.projects
  join public.workspace_members
    on workspace_members.workspace_id = projects.workspace_id
  where projects.id = p_project_id
    and projects.workspace_id = p_workspace_id
    and projects.archived_at is null
    and workspace_members.user_id = p_user_id;

  if member_role not in ('owner', 'editor') then
    raise exception 'Workspace write access is required' using errcode = '42501';
  end if;

  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(p_upload_key, 0)
  );

  select
    dataset_versions.id,
    dataset_versions.dataset_id,
    dataset_versions.source_path,
    dataset_versions.source_format,
    dataset_versions.status,
    dataset_versions.upload_status,
    dataset_versions.ingestion_claimed_at,
    datasets.name,
    dataset_versions.source_filename,
    dataset_versions.size_bytes
  into
    existing_version_id,
    existing_dataset_id,
    existing_upload_path,
    existing_source_format,
    existing_status,
    existing_upload_status,
    existing_claimed_at,
    existing_name,
    existing_source_filename,
    existing_size_bytes
  from public.dataset_versions
  join public.datasets on datasets.id = dataset_versions.dataset_id
  where dataset_versions.upload_key = p_upload_key
    and datasets.project_id = p_project_id;

  if existing_version_id is not null then
    if existing_name is distinct from p_name
      or existing_source_filename is distinct from p_source_filename
      or existing_source_format is distinct from p_source_format
      or existing_size_bytes is distinct from p_size_bytes then
      raise exception 'Idempotency key does not match the original upload request'
        using errcode = '22023';
    end if;

    if existing_claimed_at is null
      and existing_status = 'failed'
      and existing_upload_status in ('pending', 'cancelled') then
      update public.dataset_versions
      set
        status = 'processing',
        upload_status = 'pending',
        error_message = null
      where id = existing_version_id;
      existing_status := 'processing';
    end if;

    return query select
      existing_version_id,
      existing_dataset_id,
      existing_upload_path,
      existing_source_format,
      existing_status;
    return;
  end if;

  safe_slug := trim(both '-' from pg_catalog.regexp_replace(
    pg_catalog.lower(p_name),
    '[^a-z0-9]+',
    '-',
    'g'
  ));
  if safe_slug = '' then
    safe_slug := 'dataset';
  end if;

  insert into public.datasets (id, project_id, name, slug)
  values (
    created_dataset_id,
    p_project_id,
    p_name,
    safe_slug || '-' || left(created_dataset_id::text, 8)
  );

  insert into public.dataset_versions (
    id,
    dataset_id,
    version_number,
    status,
    source_filename,
    source_format,
    source_path,
    normalized_path,
    row_count,
    column_count,
    size_bytes,
    completeness,
    duplicate_percentage,
    preview,
    upload_key,
    upload_status
  ) values (
    created_version_id,
    created_dataset_id,
    1,
    'processing',
    p_source_filename,
    p_source_format,
    p_workspace_id::text || '/' || created_dataset_id::text || '/' ||
      created_version_id::text || '/original.' || p_source_format,
    p_workspace_id::text || '/' || created_dataset_id::text || '/' ||
      created_version_id::text || '/normalized.parquet',
    0,
    0,
    p_size_bytes,
    0,
    0,
    '[]'::jsonb,
    p_upload_key,
    'pending'
  );

  return query select
    created_version_id,
    created_dataset_id,
    p_workspace_id::text || '/' || created_dataset_id::text || '/' ||
      created_version_id::text || '/original.' || p_source_format,
    p_source_format,
    'processing'::text;
end;
$$;

revoke all on function public.create_dataset_upload_intent(
  uuid, uuid, uuid, text, text, text, bigint, text
) from public, anon, authenticated;
grant execute on function public.create_dataset_upload_intent(
  uuid, uuid, uuid, text, text, text, bigint, text
) to service_role;
