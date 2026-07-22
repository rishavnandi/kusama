alter table public.dataset_versions
  add column ingestion_step text not null default 'queued'
    check (ingestion_step in (
      'queued', 'validating', 'normalizing', 'profiling', 'sampling',
      'finalizing', 'ready', 'failed', 'cancelled'
    )),
  add column ingestion_progress smallint not null default 0
    check (ingestion_progress between 0 and 100),
  add column ingestion_run_id text,
  add column ingestion_started_at timestamptz,
  add column ingestion_completed_at timestamptz,
  add column ingestion_runtime_ms bigint check (ingestion_runtime_ms >= 0),
  add column source_checksum text
    check (source_checksum ~ '^[0-9a-f]{64}$'),
  add column failure_category text
    check (failure_category in (
      'validation', 'normalization', 'profiling', 'sampling',
      'finalization', 'cancelled', 'internal'
    )),
  add column failure_code text
    check (failure_code in (
      'validation_format', 'validation_columns', 'source_changed',
      'metadata_limit', 'cancelled', 'internal'
    ));

update public.dataset_versions
set
  ingestion_step = case status
    when 'ready' then 'ready'
    when 'failed' then 'failed'
    else 'queued'
  end,
  ingestion_progress = case when status = 'ready' then 100 else 0 end,
  ingestion_completed_at = case
    when status in ('ready', 'failed') then updated_at
  end;

create or replace function public.finalize_dataset_ingestion(
  p_version_id uuid,
  p_profile jsonb,
  p_preview jsonb
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  current_status text;
begin
  select dataset_versions.status into current_status
  from public.dataset_versions
  where dataset_versions.id = p_version_id
  for update;

  if current_status = 'ready' then
    return true;
  end if;
  if current_status is distinct from 'processing' then
    return false;
  end if;

  if jsonb_typeof(p_profile) is distinct from 'object'
    or jsonb_typeof(p_profile -> 'columns') is distinct from 'array'
    or jsonb_typeof(p_preview) is distinct from 'array'
    or jsonb_array_length(p_preview) > 50
    or (p_profile ->> 'column_count')::integer
      <> jsonb_array_length(p_profile -> 'columns')
    or (p_profile ->> 'row_count')::bigint < 0
    or (p_profile ->> 'size_bytes')::bigint < 0 then
    raise exception 'Invalid dataset ingestion result' using errcode = '22023';
  end if;

  delete from public.dataset_columns
  where dataset_columns.dataset_version_id = p_version_id;

  insert into public.dataset_columns (
    dataset_version_id,
    position,
    name,
    data_type,
    null_percentage,
    unique_count,
    sample
  )
  select
    p_version_id,
    column_value.ordinality::integer - 1,
    column_value.item ->> 'name',
    column_value.item ->> 'type',
    (column_value.item ->> 'null_percentage')::numeric,
    (column_value.item ->> 'unique_count')::bigint,
    column_value.item -> 'sample'
  from jsonb_array_elements(p_profile -> 'columns')
    with ordinality as column_value(item, ordinality);

  update public.dataset_versions
  set
    status = 'ready',
    error_message = null,
    row_count = (p_profile ->> 'row_count')::bigint,
    column_count = (p_profile ->> 'column_count')::integer,
    size_bytes = (p_profile ->> 'size_bytes')::bigint,
    completeness = (p_profile ->> 'completeness')::numeric,
    duplicate_percentage = (p_profile ->> 'duplicate_percentage')::numeric,
    preview = p_preview,
    ingestion_step = 'ready',
    ingestion_progress = 100,
    ingestion_completed_at = pg_catalog.now(),
    ingestion_runtime_ms = greatest(
      0,
      floor(extract(epoch from (
        pg_catalog.now() - coalesce(ingestion_started_at, pg_catalog.now())
      )) * 1000)::bigint
    ),
    failure_category = null,
    failure_code = null
  where id = p_version_id;

  return true;
end;
$$;

create or replace function public.fail_dataset_ingestion(
  p_version_id uuid,
  p_error_message text,
  p_failure_code text
)
returns void
language sql
security definer
set search_path = ''
as $$
  update public.dataset_versions
  set
    status = 'failed',
    error_message = case
      when p_failure_code = 'validation_columns' then
        'Dataset has too many columns to process.'
      when p_failure_code = 'source_changed' then
        'Dataset changed during ingestion. Please upload it again.'
      when p_failure_code = 'metadata_limit' then
        'Dataset metadata is too large to process.'
      when ingestion_step = 'validating' then
        'Dataset validation failed. Check the file encoding and row shape.'
      else p_error_message
    end,
    failure_category = case ingestion_step
      when 'validating' then 'validation'
      when 'normalizing' then 'normalization'
      when 'profiling' then 'profiling'
      when 'sampling' then 'sampling'
      when 'finalizing' then 'finalization'
      else 'internal'
    end,
    failure_code = case
      when p_failure_code in (
        'validation_columns', 'source_changed', 'metadata_limit'
      ) then p_failure_code
      when ingestion_step = 'validating' then 'validation_format'
      else 'internal'
    end,
    ingestion_step = 'failed',
    ingestion_completed_at = pg_catalog.now(),
    ingestion_runtime_ms = greatest(
      0,
      floor(extract(epoch from (
        pg_catalog.now() - coalesce(ingestion_started_at, pg_catalog.now())
      )) * 1000)::bigint
    )
  where id = p_version_id
    and status = 'processing';
$$;

create or replace function public.cancel_dataset_ingestion(p_version_id uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.dataset_versions
  set
    status = 'failed',
    ingestion_step = 'cancelled',
    failure_category = 'cancelled',
    failure_code = 'cancelled',
    error_message = 'Dataset ingestion was cancelled.',
    ingestion_completed_at = pg_catalog.now(),
    ingestion_runtime_ms = greatest(
      0,
      floor(extract(epoch from (
        pg_catalog.now() - coalesce(ingestion_started_at, pg_catalog.now())
      )) * 1000)::bigint
    )
  where id = p_version_id
    and status = 'processing';

  return found;
end;
$$;

revoke all on function public.finalize_dataset_ingestion(uuid, jsonb, jsonb)
  from public, anon, authenticated;
grant execute on function public.finalize_dataset_ingestion(uuid, jsonb, jsonb)
  to service_role;

revoke all on function public.fail_dataset_ingestion(uuid, text, text)
  from public, anon, authenticated;
grant execute on function public.fail_dataset_ingestion(uuid, text, text)
  to service_role;

revoke all on function public.cancel_dataset_ingestion(uuid)
  from public, anon, authenticated;
grant execute on function public.cancel_dataset_ingestion(uuid)
  to service_role;

drop policy if exists "Editors can create dataset files" on storage.objects;
drop policy if exists "Editors can update dataset files" on storage.objects;
drop policy if exists "Editors can delete dataset files" on storage.objects;
create policy "Editors can create pending dataset files"
on storage.objects for insert to authenticated
with check (
  bucket_id = 'datasets'
  and (select private.storage_workspace_role(name)) in ('owner', 'editor')
  and exists (
    select 1
    from public.dataset_versions
    where dataset_versions.source_path = storage.objects.name
      and dataset_versions.upload_status = 'pending'
      and dataset_versions.ingestion_claimed_at is null
  )
);

create policy "Editors can update pending dataset files"
on storage.objects for update to authenticated
using (
  bucket_id = 'datasets'
  and (select private.storage_workspace_role(name)) in ('owner', 'editor')
  and exists (
    select 1
    from public.dataset_versions
    where dataset_versions.source_path = storage.objects.name
      and dataset_versions.upload_status = 'pending'
      and dataset_versions.ingestion_claimed_at is null
  )
)
with check (
  bucket_id = 'datasets'
  and (select private.storage_workspace_role(name)) in ('owner', 'editor')
  and exists (
    select 1
    from public.dataset_versions
    where dataset_versions.source_path = storage.objects.name
      and dataset_versions.upload_status = 'pending'
      and dataset_versions.ingestion_claimed_at is null
  )
);

create policy "Editors can delete pending dataset files"
on storage.objects for delete to authenticated
using (
  bucket_id = 'datasets'
  and (select private.storage_workspace_role(name)) in ('owner', 'editor')
  and exists (
    select 1
    from public.dataset_versions
    where dataset_versions.source_path = storage.objects.name
      and dataset_versions.upload_status = 'pending'
      and dataset_versions.ingestion_claimed_at is null
  )
);
