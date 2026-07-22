alter table public.dataset_versions
  add column created_by uuid references auth.users(id) on delete set null,
  add column parent_version_id uuid references public.dataset_versions(id),
  add column health_status text not null default 'unavailable'
    check (health_status in ('healthy', 'warning', 'unavailable', 'partial')),
  add column distribution_path text,
  add column distribution_status text
    check (distribution_status in ('complete', 'partial'));

update public.dataset_versions
set created_by = (
  select workspace_members.user_id
  from public.datasets
  join public.projects on projects.id = datasets.project_id
  join public.workspace_members
    on workspace_members.workspace_id = projects.workspace_id
  where datasets.id = dataset_versions.dataset_id
    and workspace_members.role = 'owner'
  order by workspace_members.created_at
  limit 1
)
where dataset_versions.created_by is null;

alter table public.dataset_columns
  add column minimum double precision,
  add column maximum double precision,
  add column mean double precision,
  add column standard_deviation double precision,
  add column outlier_percentage numeric(5, 2)
    check (outlier_percentage between 0 and 100);

create index dataset_versions_parent_idx
  on public.dataset_versions(parent_version_id)
  where parent_version_id is not null;

create table public.resource_lineage (
  id bigint generated always as identity primary key,
  project_id uuid not null references public.projects(id),
  upstream_type text not null check (upstream_type in (
    'source', 'dataset_version', 'analysis', 'experiment', 'model'
  )),
  upstream_id text not null,
  downstream_type text not null check (downstream_type in (
    'dataset_version', 'analysis', 'experiment', 'model'
  )),
  downstream_id text not null,
  relationship text not null,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique (upstream_type, upstream_id, downstream_type, downstream_id, relationship)
);

create index resource_lineage_project_idx on public.resource_lineage(project_id);
create index resource_lineage_upstream_idx
  on public.resource_lineage(upstream_type, upstream_id);
create index resource_lineage_downstream_idx
  on public.resource_lineage(downstream_type, downstream_id);

create table public.runs (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id),
  actor_id uuid references auth.users(id) on delete set null,
  command_type text not null check (command_type in (
    'analysis.sql', 'dataset.transform', 'training.start'
  )),
  command_payload jsonb not null check (jsonb_typeof(command_payload) = 'object'),
  idempotency_key text not null,
  status text not null default 'queued' check (status in (
    'queued', 'running', 'succeeded', 'failed', 'cancelled'
  )),
  started_at timestamptz,
  completed_at timestamptz,
  runtime_ms bigint check (runtime_ms >= 0),
  input_cost_usd numeric(12, 6) check (input_cost_usd >= 0),
  output_cost_usd numeric(12, 6) check (output_cost_usd >= 0),
  failure_category text,
  error_message text,
  dispatched_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (project_id, actor_id, idempotency_key)
);

create table public.analyses (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id),
  dataset_version_id uuid not null references public.dataset_versions(id),
  run_id uuid not null unique references public.runs(id),
  name text not null,
  sql text not null,
  result_columns jsonb not null default '[]'::jsonb,
  result_rows jsonb not null default '[]'::jsonb,
  result_row_count integer not null default 0 check (result_row_count >= 0),
  result_truncated boolean not null default false,
  created_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now()
);

create table public.dataset_transform_requests (
  run_id uuid primary key references public.runs(id),
  source_version_id uuid not null references public.dataset_versions(id),
  output_version_id uuid references public.dataset_versions(id),
  name text not null,
  sql text not null,
  confirmed_at timestamptz not null
);

create table public.training_run_requests (
  run_id uuid primary key references public.runs(id),
  config jsonb not null check (jsonb_typeof(config) = 'object')
);

create index runs_project_created_idx
  on public.runs(project_id, created_at desc);
create index analyses_project_created_idx
  on public.analyses(project_id, created_at desc);

alter table public.resource_lineage enable row level security;
alter table public.runs enable row level security;
alter table public.analyses enable row level security;
alter table public.dataset_transform_requests enable row level security;
alter table public.training_run_requests enable row level security;

create policy "Members can read lineage"
on public.resource_lineage for select to authenticated
using ((select private.project_role(project_id)) is not null);

create policy "Members can read runs"
on public.runs for select to authenticated
using ((select private.project_role(project_id)) is not null);

create policy "Members can read analyses"
on public.analyses for select to authenticated
using ((select private.project_role(project_id)) is not null);

create policy "Members can read transform requests"
on public.dataset_transform_requests for select to authenticated
using ((select private.dataset_version_role(source_version_id)) is not null);

create policy "Members can read training requests"
on public.training_run_requests for select to authenticated
using (exists (
  select 1 from public.runs
  where runs.id = training_run_requests.run_id
    and (select private.project_role(runs.project_id)) is not null
));

grant select on public.resource_lineage, public.runs, public.analyses,
  public.dataset_transform_requests, public.training_run_requests to authenticated;
grant all on public.resource_lineage, public.runs, public.analyses,
  public.dataset_transform_requests, public.training_run_requests to service_role;
grant usage, select on sequence public.resource_lineage_id_seq to service_role;

drop policy if exists "Editors can delete datasets" on public.datasets;
drop policy if exists "Editors can create dataset versions" on public.dataset_versions;
drop policy if exists "Editors can update dataset versions" on public.dataset_versions;
drop policy if exists "Editors can delete dataset versions" on public.dataset_versions;
drop policy if exists "Editors can create dataset columns" on public.dataset_columns;
drop policy if exists "Editors can update dataset columns" on public.dataset_columns;
drop policy if exists "Editors can delete dataset columns" on public.dataset_columns;
revoke delete on public.datasets, public.dataset_versions from authenticated;
revoke insert, update, delete on public.dataset_versions, public.dataset_columns
  from authenticated;

create or replace function public.claim_dataset_version_creator(
  p_version_id uuid,
  p_user_id uuid
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if not exists (
    select 1
    from public.dataset_versions
    join public.datasets on datasets.id = dataset_versions.dataset_id
    join public.projects on projects.id = datasets.project_id
    join public.workspace_members
      on workspace_members.workspace_id = projects.workspace_id
     and workspace_members.user_id = p_user_id
    where dataset_versions.id = p_version_id
      and projects.archived_at is null
      and workspace_members.role in ('owner', 'editor')
  ) then
    raise exception 'Workspace write access is required' using errcode = '42501';
  end if;
  update public.dataset_versions
  set created_by = p_user_id
  where id = p_version_id and created_by is null;
end;
$$;

revoke all on function public.claim_dataset_version_creator(uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.claim_dataset_version_creator(uuid, uuid)
  to service_role;

create or replace function public.create_dataset_version_upload_intent(
  p_user_id uuid,
  p_dataset_id uuid,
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
  target_project_id uuid;
  target_workspace_id uuid;
  target_name text;
  member_role text;
  created_version_id uuid := gen_random_uuid();
  next_version integer;
  parent_id uuid;
  existing public.dataset_versions%rowtype;
begin
  if p_source_format not in ('csv', 'parquet')
    or p_size_bytes <= 0
    or length(p_upload_key) < 16 then
    raise exception 'Invalid dataset upload request' using errcode = '22023';
  end if;

  select datasets.project_id, projects.workspace_id, datasets.name,
    workspace_members.role
  into target_project_id, target_workspace_id, target_name, member_role
  from public.datasets
  join public.projects on projects.id = datasets.project_id
  join public.workspace_members
    on workspace_members.workspace_id = projects.workspace_id
   and workspace_members.user_id = p_user_id
  where datasets.id = p_dataset_id
    and projects.archived_at is null;

  if member_role is null or member_role not in ('owner', 'editor') then
    raise exception 'Workspace write access is required' using errcode = '42501';
  end if;
  if target_name is distinct from p_name then
    raise exception 'Existing dataset name cannot change' using errcode = '22023';
  end if;

  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(p_dataset_id::text, 0)
  );

  select dataset_versions.* into existing
  from public.dataset_versions
  where dataset_versions.upload_key = p_upload_key;
  if existing.id is not null then
    if existing.dataset_id is distinct from p_dataset_id
      or existing.source_filename is distinct from p_source_filename
      or existing.source_format is distinct from p_source_format
      or existing.size_bytes is distinct from p_size_bytes then
      raise exception 'Idempotency key does not match the original upload request'
        using errcode = '22023';
    end if;
    return query select existing.id, existing.dataset_id, existing.source_path,
      existing.source_format, existing.status;
    return;
  end if;

  select id, version_number + 1 into parent_id, next_version
  from public.dataset_versions
  where dataset_versions.dataset_id = p_dataset_id
  order by version_number desc
  limit 1;
  if parent_id is null then
    raise exception 'Dataset has no existing version' using errcode = '22023';
  end if;

  insert into public.dataset_versions (
    id, dataset_id, version_number, status, source_filename, source_format,
    source_path, normalized_path, row_count, column_count, size_bytes,
    completeness, duplicate_percentage, preview, upload_key, upload_status,
    created_by, parent_version_id
  ) values (
    created_version_id, p_dataset_id, next_version, 'processing',
    p_source_filename, p_source_format,
    target_workspace_id::text || '/' || p_dataset_id::text || '/' ||
      created_version_id::text || '/original.' || p_source_format,
    target_workspace_id::text || '/' || p_dataset_id::text || '/' ||
      created_version_id::text || '/normalized.parquet',
    0, 0, p_size_bytes, 0, 0, '[]'::jsonb, p_upload_key, 'pending',
    p_user_id, parent_id
  );

  insert into public.resource_lineage (
    project_id, upstream_type, upstream_id, downstream_type, downstream_id,
    relationship
  ) values (
    target_project_id, 'dataset_version', parent_id::text, 'dataset_version',
    created_version_id::text, 'new_version'
  );

  return query select created_version_id, p_dataset_id,
    target_workspace_id::text || '/' || p_dataset_id::text || '/' ||
      created_version_id::text || '/original.' || p_source_format,
    p_source_format, 'processing'::text;
end;
$$;

revoke all on function public.create_dataset_version_upload_intent(
  uuid, uuid, text, text, text, bigint, text
) from public, anon, authenticated;
grant execute on function public.create_dataset_version_upload_intent(
  uuid, uuid, text, text, text, bigint, text
) to service_role;

create or replace function public.submit_run(
  p_user_id uuid,
  p_project_id uuid,
  p_command_type text,
  p_payload jsonb,
  p_idempotency_key text
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  member_role text;
  existing_run public.runs%rowtype;
  created_run public.runs%rowtype;
  version_project_id uuid;
begin
  if p_command_type not in ('analysis.sql', 'dataset.transform', 'training.start')
    or jsonb_typeof(p_payload) is distinct from 'object'
    or length(p_idempotency_key) < 16 then
    raise exception 'Invalid run command' using errcode = '22023';
  end if;

  select workspace_members.role into member_role
  from public.projects
  join public.workspace_members
    on workspace_members.workspace_id = projects.workspace_id
  where projects.id = p_project_id
    and projects.archived_at is null
    and workspace_members.user_id = p_user_id;
  if member_role is null or member_role not in ('owner', 'editor') then
    raise exception 'Workspace write access is required' using errcode = '42501';
  end if;

  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(
      p_project_id::text || ':' || p_user_id::text || ':' || p_idempotency_key,
      0
    )
  );
  select * into existing_run from public.runs
  where project_id = p_project_id
    and actor_id = p_user_id
    and idempotency_key = p_idempotency_key;
  if existing_run.id is not null then
    if existing_run.command_type is distinct from p_command_type
      or existing_run.command_payload is distinct from p_payload then
      raise exception 'Idempotency key does not match the original command'
        using errcode = '22023';
    end if;
    return to_jsonb(existing_run) || jsonb_build_object('created', false);
  end if;

  if p_command_type in ('analysis.sql', 'dataset.transform') then
    select datasets.project_id into version_project_id
    from public.dataset_versions
    join public.datasets on datasets.id = dataset_versions.dataset_id
    where dataset_versions.id = (p_payload ->> 'dataset_version_id')::uuid
      and dataset_versions.status = 'ready';
    if version_project_id is distinct from p_project_id then
      raise exception 'Dataset version is not available' using errcode = '22023';
    end if;
  end if;
  if p_command_type = 'dataset.transform'
    and coalesce((p_payload ->> 'confirmed')::boolean, false) is not true then
    raise exception 'Dataset transformation requires confirmation'
      using errcode = '22023';
  end if;

  insert into public.runs (
    project_id, actor_id, command_type, command_payload, idempotency_key
  ) values (
    p_project_id, p_user_id, p_command_type, p_payload, p_idempotency_key
  ) returning * into created_run;

  if p_command_type = 'analysis.sql' then
    insert into public.analyses (
      project_id, dataset_version_id, run_id, name, sql, created_by
    ) values (
      p_project_id, (p_payload ->> 'dataset_version_id')::uuid, created_run.id,
      p_payload ->> 'name', p_payload ->> 'sql', p_user_id
    );
  elsif p_command_type = 'dataset.transform' then
    insert into public.dataset_transform_requests (
      run_id, source_version_id, name, sql, confirmed_at
    ) values (
      created_run.id, (p_payload ->> 'dataset_version_id')::uuid,
      p_payload ->> 'name', p_payload ->> 'sql', now()
    );
  else
    insert into public.training_run_requests (run_id, config)
    values (created_run.id, p_payload -> 'config');
  end if;

  return to_jsonb(created_run) || jsonb_build_object('created', true);
end;
$$;

revoke all on function public.submit_run(uuid, uuid, text, jsonb, text)
  from public, anon, authenticated;
grant execute on function public.submit_run(uuid, uuid, text, jsonb, text)
  to service_role;

create or replace function public.get_run_for_execution(
  p_run_id uuid,
  p_user_id uuid
)
returns jsonb
language sql
security definer
set search_path = ''
as $$
  select to_jsonb(runs) || jsonb_build_object(
    'output_version_id', dataset_transform_requests.output_version_id
  )
  from public.runs
  left join public.dataset_transform_requests
    on dataset_transform_requests.run_id = runs.id
  join public.projects on projects.id = runs.project_id
  join public.workspace_members
    on workspace_members.workspace_id = projects.workspace_id
   and workspace_members.user_id = p_user_id
  where runs.id = p_run_id
    and projects.archived_at is null;
$$;

create or replace function public.mark_run_dispatched(p_run_id uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.runs set dispatched_at = coalesce(dispatched_at, now())
  where id = p_run_id;
  if not found and not exists (
    select 1 from public.runs
    where id = p_run_id and dispatched_at is not null
  ) then
    raise exception 'Run is not queued' using errcode = '22023';
  end if;
end;
$$;

create or replace function public.start_run(p_run_id uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.runs
  set status = 'running', started_at = now(), updated_at = now()
  where id = p_run_id and status = 'queued';
  return found or exists (
    select 1 from public.runs where id = p_run_id and status = 'running'
  );
end;
$$;

create or replace function public.complete_analysis_run(
  p_run_id uuid,
  p_columns jsonb,
  p_rows jsonb,
  p_truncated boolean
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  target_analysis public.analyses%rowtype;
  target_status text;
begin
  if jsonb_typeof(p_columns) is distinct from 'array'
    or jsonb_typeof(p_rows) is distinct from 'array'
    or jsonb_array_length(p_rows) > 1000 then
    raise exception 'Invalid analysis result' using errcode = '22023';
  end if;
  select * into target_analysis from public.analyses where run_id = p_run_id;
  if target_analysis.id is null then return false; end if;
  select status into target_status from public.runs where id = p_run_id for update;
  if target_status = 'succeeded' then
    return target_analysis.result_columns = p_columns
      and target_analysis.result_rows = p_rows
      and target_analysis.result_truncated = p_truncated;
  end if;
  if target_status is distinct from 'running' then return false; end if;

  update public.analyses
  set result_columns = p_columns,
    result_rows = p_rows,
    result_row_count = jsonb_array_length(p_rows),
    result_truncated = p_truncated
  where run_id = p_run_id;

  update public.runs
  set status = 'succeeded', completed_at = now(), updated_at = now(),
    runtime_ms = greatest(0, floor(extract(epoch from (
      now() - coalesce(started_at, now())
    )) * 1000)::bigint), failure_category = null, error_message = null
  where id = p_run_id and status in ('running', 'succeeded');

  insert into public.resource_lineage (
    project_id, upstream_type, upstream_id, downstream_type, downstream_id,
    relationship
  ) values (
    target_analysis.project_id, 'dataset_version',
    target_analysis.dataset_version_id::text, 'analysis',
    target_analysis.id::text, 'analyzed'
  ) on conflict do nothing;
  return true;
end;
$$;

create or replace function public.prepare_transform_run(p_run_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  request public.dataset_transform_requests%rowtype;
  source public.dataset_versions%rowtype;
  project_id uuid;
  workspace_id uuid;
  actor_id uuid;
  next_version integer;
  output_id uuid := gen_random_uuid();
begin
  select runs.actor_id into actor_id from public.runs
  where id = p_run_id and status in ('queued', 'running')
  for update;
  if actor_id is null then return null; end if;

  select * into request from public.dataset_transform_requests
  where run_id = p_run_id for update;
  if request.output_version_id is not null then
    return jsonb_build_object(
      'source_version_id', request.source_version_id,
      'output_version_id', request.output_version_id,
      'sql', request.sql
    );
  end if;

  select dataset_versions.* into source
  from public.dataset_versions
  where dataset_versions.id = request.source_version_id
    and dataset_versions.status = 'ready';
  if source.id is null then return null; end if;

  select datasets.project_id, projects.workspace_id
  into project_id, workspace_id
  from public.datasets
  join public.projects on projects.id = datasets.project_id
  where datasets.id = source.dataset_id;

  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(source.dataset_id::text, 0)
  );
  select coalesce(max(version_number), 0) + 1 into next_version
  from public.dataset_versions where dataset_id = source.dataset_id;

  insert into public.dataset_versions (
    id, dataset_id, version_number, status, source_filename, source_format,
    source_path, normalized_path, row_count, column_count, size_bytes,
    completeness, duplicate_percentage, preview, upload_status,
    ingestion_claimed_at, ingestion_dispatched_at, ingestion_started_at,
    created_by, parent_version_id
  ) values (
    output_id, source.dataset_id, next_version, 'processing',
    'transformation.parquet', 'parquet',
    workspace_id::text || '/' || source.dataset_id::text || '/' ||
      output_id::text || '/normalized.parquet',
    workspace_id::text || '/' || source.dataset_id::text || '/' ||
      output_id::text || '/normalized.parquet',
    0, 0, 0, 0, 0, '[]'::jsonb, 'uploaded', now(), now(), now(), actor_id,
    source.id
  );
  update public.dataset_transform_requests
  set output_version_id = output_id where run_id = p_run_id;
  update public.runs
  set status = 'running', started_at = coalesce(started_at, now()), updated_at = now()
  where id = p_run_id;
  insert into public.resource_lineage (
    project_id, upstream_type, upstream_id, downstream_type, downstream_id,
    relationship, metadata
  ) values (
    project_id, 'dataset_version', source.id::text, 'dataset_version',
    output_id::text, 'transformed', jsonb_build_object('run_id', p_run_id)
  );
  return jsonb_build_object(
    'source_version_id', source.id,
    'output_version_id', output_id,
    'sql', request.sql
  );
end;
$$;

create or replace function public.complete_transform_run(p_run_id uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  if exists (select 1 from public.runs where id = p_run_id and status = 'succeeded') then
    return true;
  end if;
  update public.runs
  set status = 'succeeded', completed_at = now(), updated_at = now(),
    runtime_ms = greatest(0, floor(extract(epoch from (
      now() - coalesce(started_at, now())
    )) * 1000)::bigint), failure_category = null, error_message = null
  where id = p_run_id and status in ('running', 'succeeded');
  return found;
end;
$$;

create or replace function public.finalize_transform_run(
  p_run_id uuid,
  p_profile jsonb,
  p_preview jsonb
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  output_id uuid;
begin
  perform 1 from public.runs
  where id = p_run_id and status = 'running'
  for update;
  if not found then return false; end if;

  select output_version_id into output_id
  from public.dataset_transform_requests
  where run_id = p_run_id for update;
  if output_id is null then return false; end if;
  if not public.finalize_dataset_ingestion(output_id, p_profile, p_preview) then
    return false;
  end if;
  if not public.complete_transform_run(p_run_id) then
    raise exception 'Transform run could not be completed' using errcode = '55000';
  end if;
  return true;
end;
$$;

create or replace function public.fail_run(
  p_run_id uuid,
  p_failure_category text,
  p_error_message text
)
returns void
language sql
security definer
set search_path = ''
as $$
  with failed_run as (
    update public.runs
    set status = 'failed', completed_at = now(), updated_at = now(),
      runtime_ms = greatest(0, floor(extract(epoch from (
        now() - coalesce(started_at, now())
      )) * 1000)::bigint),
      failure_category = p_failure_category,
      error_message = p_error_message
    where id = p_run_id and status in ('queued', 'running')
    returning id
  ), failed_version as (
    select dataset_transform_requests.output_version_id
    from public.dataset_transform_requests
    join failed_run on failed_run.id = dataset_transform_requests.run_id
    where dataset_transform_requests.output_version_id is not null
  )
  update public.dataset_versions
  set status = 'failed', ingestion_step = 'failed',
    error_message = 'Dataset transformation failed.',
    failure_category = 'internal', failure_code = 'internal',
    ingestion_completed_at = now(),
    ingestion_runtime_ms = greatest(0, floor(extract(epoch from (
      now() - coalesce(ingestion_started_at, now())
    )) * 1000)::bigint)
  where id in (select output_version_id from failed_version)
    and status = 'processing';
$$;

revoke all on function public.get_run_for_execution(uuid, uuid),
  public.mark_run_dispatched(uuid), public.start_run(uuid),
  public.complete_analysis_run(uuid, jsonb, jsonb, boolean),
  public.prepare_transform_run(uuid), public.complete_transform_run(uuid),
  public.finalize_transform_run(uuid, jsonb, jsonb),
  public.fail_run(uuid, text, text) from public, anon, authenticated;
grant execute on function public.get_run_for_execution(uuid, uuid),
  public.mark_run_dispatched(uuid), public.start_run(uuid),
  public.complete_analysis_run(uuid, jsonb, jsonb, boolean),
  public.prepare_transform_run(uuid), public.complete_transform_run(uuid),
  public.finalize_transform_run(uuid, jsonb, jsonb),
  public.fail_run(uuid, text, text) to service_role;

create or replace function public.list_project_saved_analyses(
  p_user_id uuid,
  p_project_id uuid
)
returns jsonb
language sql
security definer
set search_path = ''
as $$
  select coalesce(jsonb_agg(jsonb_build_object(
    'id', analyses.id,
    'title', analyses.name,
    'dataset_name', datasets.name,
    'version_id', analyses.dataset_version_id,
    'updated_at', analyses.created_at,
    'status', runs.status
  ) order by analyses.created_at desc, analyses.id), '[]'::jsonb)
  from public.analyses
  join public.runs on runs.id = analyses.run_id
  join public.dataset_versions
    on dataset_versions.id = analyses.dataset_version_id
  join public.datasets on datasets.id = dataset_versions.dataset_id
  join public.projects on projects.id = analyses.project_id
  join public.workspace_members
    on workspace_members.workspace_id = projects.workspace_id
   and workspace_members.user_id = p_user_id
  where analyses.project_id = p_project_id
    and projects.archived_at is null;
$$;

revoke all on function public.list_project_saved_analyses(uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.list_project_saved_analyses(uuid, uuid)
  to service_role;

insert into public.resource_lineage (
  project_id, upstream_type, upstream_id, downstream_type, downstream_id,
  relationship, metadata
)
select datasets.project_id, 'source', dataset_versions.source_path,
  'dataset_version', dataset_versions.id::text, 'imported',
  jsonb_build_object('filename', dataset_versions.source_filename)
from public.dataset_versions
join public.datasets on datasets.id = dataset_versions.dataset_id
on conflict do nothing;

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
  target_project_id uuid;
  target_source_path text;
  target_normalized_path text;
  target_source_filename text;
begin
  select dataset_versions.status, datasets.project_id,
    dataset_versions.source_path, dataset_versions.normalized_path,
    dataset_versions.source_filename
  into current_status, target_project_id, target_source_path,
    target_normalized_path, target_source_filename
  from public.dataset_versions
  join public.datasets on datasets.id = dataset_versions.dataset_id
  where dataset_versions.id = p_version_id
  for update of dataset_versions;

  if current_status = 'ready' then return true; end if;
  if current_status is distinct from 'processing' then return false; end if;
  if jsonb_typeof(p_profile) is distinct from 'object'
    or jsonb_typeof(p_profile -> 'columns') is distinct from 'array'
    or jsonb_typeof(p_preview) is distinct from 'array'
    or jsonb_array_length(p_preview) > 50
    or (p_profile ->> 'column_count')::integer
      <> jsonb_array_length(p_profile -> 'columns')
    or (p_profile ->> 'row_count')::bigint < 0
    or (p_profile ->> 'size_bytes')::bigint < 0
    or p_profile ->> 'health_status' is null
    or p_profile ->> 'health_status' not in ('healthy', 'warning')
    or p_profile ->> 'distribution_status' is null
    or p_profile ->> 'distribution_status' not in ('complete', 'partial') then
    raise exception 'Invalid dataset ingestion result' using errcode = '22023';
  end if;

  delete from public.dataset_columns where dataset_version_id = p_version_id;
  insert into public.dataset_columns (
    dataset_version_id, position, name, data_type, null_percentage,
    unique_count, sample, minimum, maximum, mean, standard_deviation,
    outlier_percentage
  )
  select p_version_id, column_value.ordinality::integer - 1,
    column_value.item ->> 'name', column_value.item ->> 'type',
    (column_value.item ->> 'null_percentage')::numeric,
    (column_value.item ->> 'unique_count')::bigint,
    column_value.item -> 'sample',
    (column_value.item ->> 'minimum')::double precision,
    (column_value.item ->> 'maximum')::double precision,
    (column_value.item ->> 'mean')::double precision,
    (column_value.item ->> 'standard_deviation')::double precision,
    (column_value.item ->> 'outlier_percentage')::numeric
  from jsonb_array_elements(p_profile -> 'columns')
    with ordinality as column_value(item, ordinality);

  update public.dataset_versions
  set status = 'ready', error_message = null,
    row_count = (p_profile ->> 'row_count')::bigint,
    column_count = (p_profile ->> 'column_count')::integer,
    size_bytes = (p_profile ->> 'size_bytes')::bigint,
    completeness = (p_profile ->> 'completeness')::numeric,
    duplicate_percentage = (p_profile ->> 'duplicate_percentage')::numeric,
    preview = p_preview,
    health_status = p_profile ->> 'health_status',
    distribution_path = p_profile ->> 'distribution_path',
    distribution_status = p_profile ->> 'distribution_status',
    ingestion_step = 'ready', ingestion_progress = 100,
    ingestion_completed_at = now(),
    ingestion_runtime_ms = greatest(0, floor(extract(epoch from (
      now() - coalesce(ingestion_started_at, now())
    )) * 1000)::bigint),
    failure_category = null, failure_code = null
  where id = p_version_id;

  if target_source_path is distinct from target_normalized_path then
    insert into public.resource_lineage (
      project_id, upstream_type, upstream_id, downstream_type, downstream_id,
      relationship, metadata
    ) values (
      target_project_id, 'source', target_source_path, 'dataset_version',
      p_version_id::text, 'imported',
      jsonb_build_object('filename', target_source_filename)
    ) on conflict do nothing;
  end if;
  return true;
end;
$$;
