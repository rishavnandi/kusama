-- Launch security invariants. Cost and quota checks live in Postgres so every
-- caller (HTTP, chat, MCP, retries, and future workers) gets the same boundary.

alter table public.dataset_versions
  add column upload_expires_at timestamptz,
  add column source_size_bytes bigint not null default 0 check (source_size_bytes >= 0),
  add column compute_cost_estimate_usd numeric(12, 6) not null default 0
    check (compute_cost_estimate_usd >= 0);
update public.dataset_versions set source_size_bytes = size_bytes;

alter table public.run_compute_usage
  add column terminal_status text check (
    terminal_status is null or terminal_status in ('succeeded', 'failed', 'cancelled')
  );

alter table public.prediction_events
  add column provider_cost_usd numeric(18, 9) not null default 0
    check (provider_cost_usd >= 0),
  add column retail_cost_usd numeric(18, 9) not null default 0
    check (retail_cost_usd >= 0),
  add column cost_estimate_usd numeric(12, 6) not null default 0.02
    check (cost_estimate_usd >= 0);

alter table public.usage_ledger
  add column dataset_version_id uuid references public.dataset_versions(id) on delete set null;
alter table public.usage_ledger drop constraint if exists usage_ledger_category_check;
alter table public.usage_ledger add constraint usage_ledger_category_check
  check (category in (
    'storage', 'ingestion', 'analysis', 'training', 'inference', 'connector'
  ));
create unique index usage_ledger_dataset_version_category_unit_idx
  on public.usage_ledger(dataset_version_id, category, unit)
  where dataset_version_id is not null;

create table public.dataset_ingestion_compute_usage (
  dataset_version_id uuid primary key references public.dataset_versions(id) on delete cascade,
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  project_id uuid not null references public.projects(id) on delete cascade,
  runtime_ms bigint not null check (runtime_ms >= 0),
  provider_cost_usd numeric(18, 9) not null check (provider_cost_usd >= 0),
  retail_cost_usd numeric(18, 9) not null check (retail_cost_usd >= 0),
  terminal_status text not null check (
    terminal_status in ('succeeded', 'failed', 'cancelled')
  ),
  price_snapshot jsonb not null check (jsonb_typeof(price_snapshot) = 'object'),
  created_at timestamptz not null default now()
);

create table public.upload_cleanup_outbox (
  dataset_version_id uuid primary key references public.dataset_versions(id) on delete cascade,
  object_paths jsonb not null check (
    jsonb_typeof(object_paths) = 'array'
    and jsonb_array_length(object_paths) between 1 and 10
    and octet_length(object_paths::text) <= 8192
  ),
  attempts integer not null default 0 check (attempts >= 0),
  last_error text,
  next_attempt_at timestamptz not null default now(),
  completed_at timestamptz,
  created_at timestamptz not null default now()
);

create table public.dataset_output_reservations (
  run_id uuid primary key references public.runs(id) on delete cascade,
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  reserved_bytes bigint not null check (reserved_bytes between 1 and 52428800),
  status text not null default 'reserved' check (
    status in ('reserved', 'completed', 'released')
  ),
  dataset_version_id uuid unique references public.dataset_versions(id) on delete set null,
  created_at timestamptz not null default now(),
  settled_at timestamptz
);
create index dataset_output_reservations_workspace_status_idx
  on public.dataset_output_reservations(workspace_id, status, created_at desc);

create table public.run_output_cleanup_outbox (
  run_id uuid primary key references public.runs(id) on delete cascade,
  dataset_paths jsonb not null check (
    jsonb_typeof(dataset_paths) = 'array'
    and jsonb_array_length(dataset_paths) between 0 and 10
    and octet_length(dataset_paths::text) <= 8192
  ),
  artifact_paths jsonb not null check (
    jsonb_typeof(artifact_paths) = 'array'
    and jsonb_array_length(artifact_paths) between 1 and 10
    and octet_length(artifact_paths::text) <= 8192
  ),
  attempts integer not null default 0 check (attempts >= 0),
  last_error text,
  next_attempt_at timestamptz not null default now(),
  completed_at timestamptz,
  created_at timestamptz not null default now()
);

create unique index dataset_transform_requests_output_version_idx
  on public.dataset_transform_requests(output_version_id)
  where output_version_id is not null;

-- Transform outputs created before this migration used a random dataset UUID.
-- Resolve those rows through their durable request instead of assuming that a
-- derived dataset ID always equals its run ID.
create or replace function private.dataset_output_run_id(
  p_dataset_version_id uuid
) returns uuid
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(
    (select requests.run_id
     from public.dataset_transform_requests requests
     where requests.output_version_id = p_dataset_version_id
     limit 1),
    p_dataset_version_id
  );
$$;
revoke all on function private.dataset_output_run_id(uuid)
  from public, anon, authenticated;

create table public.api_operation_usage (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  billing_owner_id uuid not null references auth.users(id) on delete cascade,
  operation text not null check (
    operation in ('dataset.query', 'dataset.rows', 'dataset.remote_import')
  ),
  status text not null default 'reserved' check (
    status in ('reserved', 'succeeded', 'failed', 'cancelled')
  ),
  created_at timestamptz not null default now(),
  completed_at timestamptz
);
create index api_operation_usage_owner_created_idx
  on public.api_operation_usage(billing_owner_id, operation, created_at desc);

alter table public.dataset_ingestion_compute_usage enable row level security;
alter table public.upload_cleanup_outbox enable row level security;
alter table public.dataset_output_reservations enable row level security;
alter table public.run_output_cleanup_outbox enable row level security;
alter table public.api_operation_usage enable row level security;

create policy "Project members can read ingestion compute usage"
on public.dataset_ingestion_compute_usage for select to authenticated
using ((select private.project_role(project_id)) is not null);

grant select on public.dataset_ingestion_compute_usage to authenticated;
grant all on public.dataset_ingestion_compute_usage, public.upload_cleanup_outbox,
  public.dataset_output_reservations, public.run_output_cleanup_outbox,
  public.api_operation_usage to service_role;
revoke all on public.upload_cleanup_outbox, public.dataset_output_reservations,
  public.run_output_cleanup_outbox, public.api_operation_usage
  from public, anon, authenticated;

create or replace function private.account_launch_limits(p_user_id uuid)
returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  select case
    when entitlement.plan = 'admin' then jsonb_build_object(
      'plan', 'admin',
      'daily_ingestion_jobs', 500,
      'daily_ingestion_bytes', 53687091200,
      'account_storage_bytes', 107374182400,
      'concurrent_ingestions', 8,
      'prediction_keys', 100,
      'prediction_rpm', 2000,
      'daily_predictions', 1000000,
      'api_operation_rpm', 240,
      'daily_api_operations', 10000,
      'concurrent_api_operations', 10
    )
    when entitlement.plan = 'pro'
      and entitlement.subscription_status in ('active', 'trialing')
    then jsonb_build_object(
      'plan', 'pro',
      'daily_ingestion_jobs', 100,
      'daily_ingestion_bytes', 5368709120,
      'account_storage_bytes', 21474836480,
      'concurrent_ingestions', 2,
      'prediction_keys', 10,
      'prediction_rpm', 600,
      'daily_predictions', 100000,
      'api_operation_rpm', 60,
      'daily_api_operations', 1000,
      'concurrent_api_operations', 3
    )
    else jsonb_build_object(
      'plan', 'free',
      'daily_ingestion_jobs', 5,
      'daily_ingestion_bytes', 262144000,
      'account_storage_bytes', 1073741824,
      'concurrent_ingestions', 1,
      'prediction_keys', 3,
      'prediction_rpm', 60,
      'daily_predictions', 1000,
      'api_operation_rpm', 10,
      'daily_api_operations', 50,
      'concurrent_api_operations', 1
    ) end
  from (select 1) fallback
  left join public.account_entitlements entitlement
    on entitlement.user_id = p_user_id;
$$;

revoke all on function private.account_launch_limits(uuid)
  from public, anon, authenticated;

create or replace function private.workspace_billing_owner(p_workspace_id uuid)
returns uuid
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(
    workspaces.billing_owner_id,
    (select workspace_members.user_id
      from public.workspace_members
      where workspace_members.workspace_id = p_workspace_id
        and workspace_members.role = 'owner'
      order by workspace_members.created_at, workspace_members.user_id
      limit 1)
  )
  from public.workspaces where id = p_workspace_id;
$$;

revoke all on function private.workspace_billing_owner(uuid)
  from public, anon, authenticated;

create or replace function private.assert_workspace_budget(
  p_workspace_id uuid,
  p_additional_cost numeric
) returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  budget_limit numeric;
  hard boolean;
  committed numeric;
begin
  if p_additional_cost < 0 then
    raise exception 'Budget reservation cannot be negative' using errcode = '22023';
  end if;
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('workspace-budget:' || p_workspace_id::text, 0)
  );
  insert into public.workspace_budgets (workspace_id)
  values (p_workspace_id) on conflict do nothing;
  select monthly_limit_usd, hard_limit into budget_limit, hard
  from public.workspace_budgets
  where workspace_id = p_workspace_id
  for update;

  update public.prediction_events
  set aggregate = jsonb_set(aggregate, '{reserved}', 'false'::jsonb, true),
    cost_estimate_usd = 0
  from public.projects
  where projects.id = prediction_events.project_id
    and projects.workspace_id = p_workspace_id
    and prediction_events.aggregate ->> 'reserved' = 'true'
    and coalesce(
      (prediction_events.aggregate ->> 'reserved_until')::timestamptz,
      prediction_events.occurred_at + interval '10 minutes'
    ) < now();

  select
    coalesce((select sum(retail_cost_usd)
      from public.run_compute_usage
      where workspace_id = p_workspace_id
        and created_at >= date_trunc('month', now())), 0)
    + coalesce((select sum(retail_cost_usd)
      from public.dataset_ingestion_compute_usage
      where workspace_id = p_workspace_id
        and created_at >= date_trunc('month', now())), 0)
    + coalesce((select sum(case
        when prediction_events.aggregate ->> 'reserved' = 'true'
          then prediction_events.cost_estimate_usd
        else prediction_events.retail_cost_usd end)
      from public.prediction_events
      join public.projects on projects.id = prediction_events.project_id
      where projects.workspace_id = p_workspace_id
        and prediction_events.occurred_at >= date_trunc('month', now())), 0)
    + coalesce((select sum(usage_ledger.cost_usd)
      from public.usage_ledger
      where workspace_id = p_workspace_id
        and occurred_at >= date_trunc('month', now())
        and not exists (
          select 1 from public.run_compute_usage
          where run_compute_usage.run_id = usage_ledger.run_id
        )
        and dataset_version_id is null
        and category <> 'inference'), 0)
    + coalesce((select sum(runs.cost_estimate_usd)
      from public.runs
      join public.projects on projects.id = runs.project_id
      where projects.workspace_id = p_workspace_id
        and runs.status in ('queued', 'waiting_approval', 'running')), 0)
    + coalesce((select sum(dataset_versions.compute_cost_estimate_usd)
      from public.dataset_versions
      join public.datasets on datasets.id = dataset_versions.dataset_id
      join public.projects on projects.id = datasets.project_id
      where projects.workspace_id = p_workspace_id
        and dataset_versions.status = 'processing'
        and dataset_versions.upload_status in ('pending', 'uploaded')), 0)
  into committed;

  if hard and committed + p_additional_cost > budget_limit then
    raise exception 'Workspace usage budget exceeded' using errcode = 'P0001';
  end if;
end;
$$;

revoke all on function private.assert_workspace_budget(uuid, numeric)
  from public, anon, authenticated;

create or replace function private.worst_case_ingestion_cost()
returns numeric
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  cpu_rate numeric;
  memory_rate numeric;
begin
  select usd_per_unit_second into cpu_rate
  from public.compute_resource_prices
  where resource_type = 'cpu' and resource_name = 'physical-core'
  order by effective_at desc limit 1;
  select usd_per_unit_second into memory_rate
  from public.compute_resource_prices
  where resource_type = 'memory' and resource_name = 'gib'
  order by effective_at desc limit 1;
  if cpu_rate is null or memory_rate is null then
    raise exception 'Compute pricing is unavailable' using errcode = 'P0002';
  end if;
  -- Secretful storage wrapper (2 CPU/2 GiB, 20m) plus isolated parser
  -- (2 CPU/2 GiB, 15m). They overlap while the wrapper awaits the parser.
  return round((
    1200 * (2 * cpu_rate + 2 * memory_rate)
    + 900 * (2 * cpu_rate + 2 * memory_rate)
  ) * 1.05, 6);
end;
$$;

revoke all on function private.worst_case_ingestion_cost()
  from public, anon, authenticated;

create or replace function private.enforce_dataset_intake_quota()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  target_workspace_id uuid;
  target_owner_id uuid;
  limits jsonb;
  daily_jobs bigint;
  daily_bytes numeric;
  stored_bytes numeric;
  active_jobs bigint;
  ingestion_estimate numeric;
begin
  if new.upload_status = 'uploaded' and exists (
    select 1 from public.dataset_output_reservations
    where run_id = new.id and status = 'reserved'
  ) then
    if new.size_bytes > 52428800 then
      raise exception 'Derived dataset exceeds its storage reservation'
        using errcode = 'P0001';
    end if;
    return new;
  end if;
  if new.upload_status <> 'pending' then
    return new;
  end if;
  if new.size_bytes <= 0 or new.size_bytes > 50000000 then
    raise exception 'Dataset exceeds the database upload limit' using errcode = 'P0001';
  end if;

  select projects.workspace_id,
    private.workspace_billing_owner(projects.workspace_id)
  into target_workspace_id, target_owner_id
  from public.datasets
  join public.projects on projects.id = datasets.project_id
  join public.workspaces on workspaces.id = projects.workspace_id
  where datasets.id = new.dataset_id;
  if target_workspace_id is null or target_owner_id is null then
    raise exception 'Dataset workspace is unavailable' using errcode = '22023';
  end if;

  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('ingestion-account:' || target_owner_id::text, 0)
  );
  limits := private.account_launch_limits(target_owner_id);

  select count(*), coalesce(sum(dataset_versions.source_size_bytes), 0)
  into daily_jobs, daily_bytes
  from public.dataset_versions
  join public.datasets on datasets.id = dataset_versions.dataset_id
  join public.projects on projects.id = datasets.project_id
  where private.workspace_billing_owner(projects.workspace_id) = target_owner_id
    and dataset_versions.created_at >= date_trunc('day', now())
    and dataset_versions.upload_key is not null;
  select daily_jobs + count(*), daily_bytes + coalesce(sum(reserved_bytes), 0)
  into daily_jobs, daily_bytes
  from public.dataset_output_reservations
  where private.workspace_billing_owner(workspace_id) = target_owner_id
    and created_at >= date_trunc('day', now());

  select coalesce(sum(case
      when dataset_versions.source_path is distinct from dataset_versions.normalized_path
      then dataset_versions.source_size_bytes + dataset_versions.size_bytes
      else dataset_versions.size_bytes end), 0),
    count(*) filter (
      where dataset_versions.status = 'processing'
        and dataset_versions.upload_status in ('pending', 'uploaded')
        and not exists (
          select 1 from public.dataset_output_reservations reservation
          where reservation.run_id =
              private.dataset_output_run_id(dataset_versions.id)
            and reservation.status = 'reserved'
        )
    )
  into stored_bytes, active_jobs
  from public.dataset_versions
  join public.datasets on datasets.id = dataset_versions.dataset_id
  join public.projects on projects.id = datasets.project_id
  where private.workspace_billing_owner(projects.workspace_id) = target_owner_id
    and dataset_versions.upload_status <> 'cancelled';
  select stored_bytes + coalesce(sum(reserved_bytes), 0),
    active_jobs + count(*)
  into stored_bytes, active_jobs
  from public.dataset_output_reservations
  where private.workspace_billing_owner(workspace_id) = target_owner_id
    and status = 'reserved';

  if daily_jobs >= (limits ->> 'daily_ingestion_jobs')::bigint
    or daily_bytes + new.size_bytes > (limits ->> 'daily_ingestion_bytes')::numeric then
    raise exception 'Daily dataset ingestion quota exceeded' using errcode = 'P0001';
  end if;
  if stored_bytes + new.size_bytes + 52428800
      > (limits ->> 'account_storage_bytes')::numeric then
    raise exception 'Account dataset storage quota exceeded' using errcode = 'P0001';
  end if;
  if active_jobs >= (limits ->> 'concurrent_ingestions')::bigint then
    raise exception 'Concurrent dataset ingestion quota exceeded' using errcode = 'P0001';
  end if;

  ingestion_estimate := private.worst_case_ingestion_cost();
  perform private.assert_workspace_budget(target_workspace_id, ingestion_estimate);
  new.upload_expires_at := now() + interval '1 hour';
  new.source_size_bytes := new.size_bytes;
  new.compute_cost_estimate_usd := ingestion_estimate;
  return new;
end;
$$;

revoke all on function private.enforce_dataset_intake_quota()
  from public, anon, authenticated;
create trigger enforce_dataset_intake_quota
before insert on public.dataset_versions
for each row execute function private.enforce_dataset_intake_quota();
create trigger enforce_dataset_retry_quota
before update of upload_status on public.dataset_versions
for each row when (
  new.upload_status = 'pending' and old.upload_status is distinct from 'pending'
)
execute function private.enforce_dataset_intake_quota();

create or replace function private.reserve_derived_dataset_output()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  target_workspace_id uuid;
  target_owner_id uuid;
  limits jsonb;
  daily_jobs bigint;
  daily_bytes numeric;
  stored_bytes numeric;
  active_jobs bigint;
begin
  if new.command_type = 'training.start' then
    insert into public.run_output_cleanup_outbox (
      run_id, dataset_paths, artifact_paths
    ) values (
      new.id,
      '[]'::jsonb,
      to_jsonb(array[
        new.project_id::text || '/' || new.id::text || '/model.tar.gz',
        new.project_id::text || '/' || new.id::text || '/metrics.json',
        new.project_id::text || '/' || new.id::text || '/training.jsonl'
      ])
    );
  end if;
  if new.command_type not in (
    'dataset.transform', 'prediction.batch', 'connector.import'
  ) then
    return new;
  end if;
  select projects.workspace_id,
    private.workspace_billing_owner(projects.workspace_id)
  into target_workspace_id, target_owner_id
  from public.projects where projects.id = new.project_id;
  if target_workspace_id is null or target_owner_id is null then
    raise exception 'Derived dataset workspace is unavailable' using errcode = '22023';
  end if;
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('ingestion-account:' || target_owner_id::text, 0)
  );
  limits := private.account_launch_limits(target_owner_id);

  select count(*), coalesce(sum(source_size_bytes), 0)
  into daily_jobs, daily_bytes
  from public.dataset_versions
  join public.datasets on datasets.id = dataset_versions.dataset_id
  join public.projects on projects.id = datasets.project_id
  where private.workspace_billing_owner(projects.workspace_id) = target_owner_id
    and dataset_versions.created_at >= date_trunc('day', now())
    and dataset_versions.upload_key is not null;
  select daily_jobs + count(*), daily_bytes + coalesce(sum(reserved_bytes), 0)
  into daily_jobs, daily_bytes
  from public.dataset_output_reservations
  where private.workspace_billing_owner(workspace_id) = target_owner_id
    and created_at >= date_trunc('day', now());

  select coalesce(sum(case
      when dataset_versions.source_path is distinct from dataset_versions.normalized_path
      then dataset_versions.source_size_bytes + dataset_versions.size_bytes
      else dataset_versions.size_bytes end), 0),
    count(*) filter (
      where dataset_versions.status = 'processing'
        and dataset_versions.upload_status in ('pending', 'uploaded')
        and not exists (
          select 1 from public.dataset_output_reservations reservation
          where reservation.run_id =
              private.dataset_output_run_id(dataset_versions.id)
            and reservation.status = 'reserved'
        )
    )
  into stored_bytes, active_jobs
  from public.dataset_versions
  join public.datasets on datasets.id = dataset_versions.dataset_id
  join public.projects on projects.id = datasets.project_id
  where private.workspace_billing_owner(projects.workspace_id) = target_owner_id
    and dataset_versions.upload_status <> 'cancelled';
  select stored_bytes + coalesce(sum(reserved_bytes), 0), active_jobs + count(*)
  into stored_bytes, active_jobs
  from public.dataset_output_reservations
  where private.workspace_billing_owner(workspace_id) = target_owner_id
    and status = 'reserved';

  if daily_jobs >= (limits ->> 'daily_ingestion_jobs')::bigint
    or daily_bytes + 52428800 > (limits ->> 'daily_ingestion_bytes')::numeric then
    raise exception 'Daily derived dataset quota exceeded' using errcode = 'P0001';
  end if;
  if stored_bytes + 52428800 > (limits ->> 'account_storage_bytes')::numeric then
    raise exception 'Account dataset storage quota exceeded' using errcode = 'P0001';
  end if;
  if active_jobs >= (limits ->> 'concurrent_ingestions')::bigint then
    raise exception 'Concurrent derived dataset quota exceeded' using errcode = 'P0001';
  end if;
  insert into public.dataset_output_reservations (
    run_id, workspace_id, reserved_bytes
  ) values (new.id, target_workspace_id, 52428800);
  if new.command_type = 'prediction.batch' then
    insert into public.run_output_cleanup_outbox (
      run_id, dataset_paths, artifact_paths
    ) values (
      new.id,
      to_jsonb(array[
        new.project_id::text || '/batch/' || new.id::text || '/normalized.parquet',
        new.project_id::text || '/batch/' || new.id::text || '/distributions.json'
      ]),
      to_jsonb(array[
        new.project_id::text || '/' || new.id::text || '/predictions.parquet'
      ])
    );
  elsif new.command_type = 'connector.import' then
    insert into public.run_output_cleanup_outbox (
      run_id, dataset_paths, artifact_paths
    ) values (
      new.id,
      to_jsonb(array[
        new.project_id::text || '/connector/' || new.id::text || '/normalized.parquet',
        new.project_id::text || '/connector/' || new.id::text || '/distributions.json'
      ]),
      to_jsonb(array[
        new.project_id::text || '/' || new.id::text || '/connector.parquet'
      ])
    );
  end if;
  return new;
end;
$$;

revoke all on function private.reserve_derived_dataset_output()
  from public, anon, authenticated;
create trigger reserve_derived_dataset_output
after insert on public.runs for each row
execute function private.reserve_derived_dataset_output();

create or replace function private.settle_derived_dataset_output()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  output_run_id uuid;
begin
  output_run_id := private.dataset_output_run_id(new.id);
  if new.status = 'ready' then
    update public.dataset_output_reservations
    set status = 'completed', dataset_version_id = new.id, settled_at = now()
    where run_id = output_run_id and status = 'reserved'
      and new.size_bytes <= reserved_bytes;
    if exists (
      select 1 from public.dataset_output_reservations
      where run_id = output_run_id and status = 'reserved'
    ) then
      raise exception 'Derived dataset exceeds its storage reservation'
        using errcode = 'P0001';
    end if;
    update public.run_output_cleanup_outbox
    set completed_at = now(), last_error = null
    where run_id = output_run_id and completed_at is null;
  elsif new.status = 'failed' then
    update public.dataset_output_reservations
    set status = 'released', dataset_version_id = new.id, settled_at = now()
    where run_id = output_run_id and status = 'reserved';
  end if;
  return new;
end;
$$;

revoke all on function private.settle_derived_dataset_output()
  from public, anon, authenticated;
create trigger settle_derived_dataset_output
after insert or update of status, size_bytes on public.dataset_versions
for each row execute function private.settle_derived_dataset_output();

-- Use the run ID for the transform output as connector/batch already do. This
-- lets one durable reservation follow the object from run intake to dataset.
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
  output_id uuid := p_run_id;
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

create or replace function private.enforce_prediction_key_limits()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  target_owner_id uuid;
  limits jsonb;
  active_keys bigint;
begin
  select private.workspace_billing_owner(projects.workspace_id)
  into target_owner_id
  from public.projects
  join public.workspaces on workspaces.id = projects.workspace_id
  where projects.id = new.project_id;
  if target_owner_id is null then
    raise exception 'Prediction project is unavailable' using errcode = '22023';
  end if;
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('prediction-keys:' || target_owner_id::text, 0)
  );
  limits := private.account_launch_limits(target_owner_id);
  if new.rate_limit_per_minute > (limits ->> 'prediction_rpm')::integer then
    raise exception 'Prediction rate exceeds the account plan' using errcode = 'P0001';
  end if;
  if new.revoked_at is null and (new.expires_at is null or new.expires_at > now()) then
    select count(*) into active_keys
    from public.prediction_api_keys
    join public.projects on projects.id = prediction_api_keys.project_id
    where private.workspace_billing_owner(projects.workspace_id) = target_owner_id
      and prediction_api_keys.id <> new.id
      and revoked_at is null
      and (expires_at is null or expires_at > now());
    if active_keys >= (limits ->> 'prediction_keys')::bigint then
      raise exception 'Prediction key limit reached' using errcode = 'P0001';
    end if;
  end if;
  return new;
end;
$$;

revoke all on function private.enforce_prediction_key_limits()
  from public, anon, authenticated;
create trigger enforce_prediction_key_limits
before insert or update of rate_limit_per_minute, project_id, revoked_at, expires_at
on public.prediction_api_keys
for each row execute function private.enforce_prediction_key_limits();

drop function public.reserve_prediction_request(uuid);
create function public.reserve_prediction_request(p_key_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  target_key public.prediction_api_keys%rowtype;
  target_deployment public.deployments%rowtype;
  target_owner_id uuid;
  target_workspace_id uuid;
  limits jsonb;
  key_recent_count bigint;
  account_recent_count bigint;
  daily_count bigint;
  event_id bigint;
  model_input_schema jsonb;
  model_storage_path text;
  predictor_model_name text;
begin
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('prediction:' || p_key_id::text, 0)
  );

  if not exists (
    select 1 from public.feature_flags
    where key = 'online_inference' and enabled
  ) then
    raise exception 'Online inference is disabled' using errcode = '22023';
  end if;

  select * into target_key
  from public.prediction_api_keys
  where id = p_key_id
    and revoked_at is null
    and (expires_at is null or expires_at > now());
  if target_key.id is null then
    raise exception 'Prediction credential is not available' using errcode = '42501';
  end if;

  select * into target_deployment
  from public.deployments
  where id = target_key.deployment_id
    and project_id = target_key.project_id
    and status = 'active'
    and active_model_version_id is not null;
  if target_deployment.id is null then
    raise exception 'Deployment is not active' using errcode = '22023';
  end if;
  select model_versions.input_schema, artifacts.storage_path,
    experiment_candidates.metrics ->> 'predictor_model'
  into model_input_schema, model_storage_path, predictor_model_name
  from public.model_versions
  join public.artifacts on artifacts.id = model_versions.model_artifact_id
  join public.experiment_candidates
    on experiment_candidates.id = model_versions.candidate_id
  where model_versions.id = target_deployment.active_model_version_id
    and model_versions.project_id = target_key.project_id;
  if model_input_schema is null or model_storage_path is null then
    raise exception 'Prediction model is not ready' using errcode = '22023';
  end if;

  select private.workspace_billing_owner(projects.workspace_id), projects.workspace_id
  into target_owner_id, target_workspace_id
  from public.projects
  join public.workspaces on workspaces.id = projects.workspace_id
  where projects.id = target_key.project_id;
  if target_owner_id is null or target_workspace_id is null then
    raise exception 'Prediction workspace is unavailable' using errcode = '22023';
  end if;
  limits := private.account_launch_limits(target_owner_id);

  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('prediction-account:' || target_owner_id::text, 0)
  );
  select count(*) filter (
      where prediction_api_key_id = target_key.id
        and occurred_at >= now() - interval '1 minute'
    ),
    count(*) filter (where occurred_at >= now() - interval '1 minute'),
    count(*) filter (where occurred_at >= date_trunc('day', now()))
  into key_recent_count, account_recent_count, daily_count
  from public.prediction_events
  join public.projects on projects.id = prediction_events.project_id
  where private.workspace_billing_owner(projects.workspace_id) = target_owner_id
    and occurred_at >= date_trunc('day', now());

  if key_recent_count >= target_key.rate_limit_per_minute
    or account_recent_count >= (limits ->> 'prediction_rpm')::bigint
    or daily_count >= (limits ->> 'daily_predictions')::bigint then
    raise exception 'Prediction rate limit exceeded' using errcode = 'P0001';
  end if;

  perform private.assert_workspace_budget(target_workspace_id, 0.02);

  insert into public.prediction_events (
    project_id, deployment_id, model_version_id, prediction_api_key_id,
    status, schema_valid, aggregate, cost_estimate_usd
  ) values (
    target_key.project_id, target_deployment.id,
    target_deployment.active_model_version_id, target_key.id,
    'failed', false, jsonb_build_object(
      'reserved', true, 'reserved_until', now() + interval '1 minute'
    ), 0.02
  ) returning id into event_id;
  return jsonb_build_object(
    'event_id', event_id,
    'model_version_id', target_deployment.active_model_version_id,
    'input_schema', model_input_schema,
    'storage_path', model_storage_path,
    'model_name', predictor_model_name
  );
end;
$$;

revoke all on function public.reserve_prediction_request(uuid)
  from public, anon, authenticated;
grant execute on function public.reserve_prediction_request(uuid) to service_role;

create or replace function public.claim_prediction_request(p_event_id bigint)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.prediction_events
  set aggregate = aggregate || jsonb_build_object(
    'gateway_claimed', true,
    'reserved_until', now() + interval '15 minutes'
  )
  where id = p_event_id
    and aggregate ->> 'reserved' = 'true'
    and coalesce(
      (aggregate ->> 'reserved_until')::timestamptz,
      occurred_at + interval '10 minutes'
    ) > now();
  return found;
end;
$$;

revoke all on function public.claim_prediction_request(bigint)
  from public, anon, authenticated;
grant execute on function public.claim_prediction_request(bigint) to service_role;

create or replace function public.record_prediction_event_usage(
  p_event_id bigint,
  p_status text,
  p_latency_ms integer,
  p_schema_valid boolean,
  p_aggregate jsonb
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  cpu_rate numeric;
  memory_rate numeric;
  provider_cost numeric;
  retail_cost numeric;
begin
  if p_status not in ('succeeded', 'failed')
    or p_latency_ms < 0
    or jsonb_typeof(p_aggregate) is distinct from 'object'
    or octet_length(p_aggregate::text) > 65536 then
    raise exception 'Invalid prediction usage' using errcode = '22023';
  end if;
  select usd_per_unit_second into cpu_rate
  from public.compute_resource_prices
  where resource_type = 'cpu' and resource_name = 'physical-core'
  order by effective_at desc limit 1;
  select usd_per_unit_second into memory_rate
  from public.compute_resource_prices
  where resource_type = 'memory' and resource_name = 'gib'
  order by effective_at desc limit 1;
  if cpu_rate is null or memory_rate is null then
    raise exception 'Compute pricing is unavailable' using errcode = 'P0002';
  end if;
  provider_cost := round((p_latency_ms::numeric / 1000) * (
    2 * cpu_rate + 4 * memory_rate
  ), 9);
  retail_cost := round(provider_cost * 1.05, 9);
  update public.prediction_events
  set status = p_status,
    latency_ms = p_latency_ms,
    schema_valid = p_schema_valid,
    aggregate = p_aggregate,
    provider_cost_usd = provider_cost,
    retail_cost_usd = retail_cost
  where id = p_event_id and aggregate ->> 'reserved' = 'true';
  return found;
end;
$$;

revoke all on function public.record_prediction_event_usage(
  bigint, text, integer, boolean, jsonb
) from public, anon, authenticated;
grant execute on function public.record_prediction_event_usage(
  bigint, text, integer, boolean, jsonb
) to service_role;

create or replace function public.reserve_api_operation(
  p_user_id uuid,
  p_workspace_id uuid,
  p_operation text
) returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  limits jsonb;
  recent_count bigint;
  daily_count bigint;
  active_count bigint;
  reservation_id uuid;
  target_owner_id uuid;
begin
  if p_operation not in ('dataset.query', 'dataset.rows', 'dataset.remote_import')
    or not exists (
      select 1 from public.workspace_members
      where workspace_id = p_workspace_id and user_id = p_user_id
    ) then
    raise exception 'Invalid API operation reservation' using errcode = '22023';
  end if;
  target_owner_id := private.workspace_billing_owner(p_workspace_id);
  if target_owner_id is null then
    raise exception 'Invalid API operation reservation' using errcode = '22023';
  end if;
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('api-operation:' || target_owner_id::text, 0)
  );
  limits := private.account_launch_limits(target_owner_id);
  update public.api_operation_usage
  set status = 'cancelled', completed_at = now()
  where billing_owner_id = target_owner_id and status = 'reserved'
    and created_at < now() - case when operation = 'dataset.remote_import'
      then interval '10 minutes' else interval '2 minutes' end;
  select count(*) filter (where created_at >= now() - interval '1 minute'),
    count(*) filter (where created_at >= date_trunc('day', now())),
    count(*) filter (where status = 'reserved')
  into recent_count, daily_count, active_count
  from public.api_operation_usage
  where billing_owner_id = target_owner_id
    and case when p_operation = 'dataset.remote_import'
      then operation = p_operation else operation <> 'dataset.remote_import' end;
  if p_operation = 'dataset.remote_import' then
    if daily_count >= (limits ->> 'daily_ingestion_jobs')::bigint
      or active_count >= (limits ->> 'concurrent_ingestions')::bigint then
      raise exception 'Remote dataset import quota exceeded' using errcode = 'P0001';
    end if;
  elsif recent_count >= (limits ->> 'api_operation_rpm')::bigint
    or daily_count >= (limits ->> 'daily_api_operations')::bigint
    or active_count >= (limits ->> 'concurrent_api_operations')::bigint then
    raise exception 'Dataset query quota exceeded' using errcode = 'P0001';
  end if;
  insert into public.api_operation_usage (
    user_id, billing_owner_id, operation
  ) values (
    p_user_id, target_owner_id, p_operation
  ) returning id into reservation_id;
  return reservation_id;
end;
$$;

create or replace function public.settle_api_operation(
  p_reservation_id uuid,
  p_status text
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_status not in ('succeeded', 'failed', 'cancelled') then
    raise exception 'Invalid API operation status' using errcode = '22023';
  end if;
  update public.api_operation_usage
  set status = p_status, completed_at = now()
  where id = p_reservation_id and status = 'reserved';
  return found or exists (
    select 1 from public.api_operation_usage
    where id = p_reservation_id and status = p_status
  );
end;
$$;

revoke all on function public.reserve_api_operation(uuid, uuid, text),
  public.settle_api_operation(uuid, text)
  from public, anon, authenticated;
grant execute on function public.reserve_api_operation(uuid, uuid, text),
  public.settle_api_operation(uuid, text)
  to service_role;

create or replace function private.queue_failed_dataset_cleanup()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  insert into public.upload_cleanup_outbox (dataset_version_id, object_paths)
  values (
    new.id,
    to_jsonb(array_remove(array[
      nullif(new.source_path, ''),
      nullif(new.normalized_path, ''),
      nullif(new.distribution_path, ''),
      nullif(regexp_replace(new.normalized_path, '/[^/]+$', '/distributions.json'), '')
    ], null))
  )
  on conflict (dataset_version_id) do update
  set object_paths = excluded.object_paths,
    completed_at = null,
    last_error = null,
    next_attempt_at = now();
  return new;
end;
$$;

revoke all on function private.queue_failed_dataset_cleanup()
  from public, anon, authenticated;
create trigger queue_failed_dataset_cleanup
after update of status on public.dataset_versions
for each row when (new.status = 'failed' and old.status is distinct from 'failed')
execute function private.queue_failed_dataset_cleanup();

create or replace function public.claim_expired_upload_intents(
  p_limit integer default 100
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  result jsonb;
begin
  with expired as (
    select dataset_versions.id, dataset_versions.source_path,
      dataset_versions.normalized_path, dataset_versions.distribution_path
    from public.dataset_versions
    where upload_status = 'pending'
      and ingestion_claimed_at is null
      and upload_expires_at <= now()
    order by upload_expires_at
    for update skip locked
    limit least(greatest(p_limit, 1), 500)
  ), marked as (
    update public.dataset_versions
    set status = 'failed', upload_status = 'cancelling',
      ingestion_step = 'failed', ingestion_completed_at = now(),
      failure_category = 'cancelled', failure_code = 'cancelled',
      error_message = 'Dataset upload expired before completion.'
    from expired
    where dataset_versions.id = expired.id
    returning dataset_versions.id, expired.source_path,
      expired.normalized_path, expired.distribution_path
  ), queued as (
    insert into public.upload_cleanup_outbox (dataset_version_id, object_paths)
    select id, to_jsonb(array_remove(array[
      nullif(source_path, ''), nullif(normalized_path, ''),
      nullif(distribution_path, ''),
      nullif(regexp_replace(normalized_path, '/[^/]+$', '/distributions.json'), '')
    ], null)) from marked
    on conflict (dataset_version_id) do update
    set object_paths = excluded.object_paths, completed_at = null,
      last_error = null, next_attempt_at = now()
    returning dataset_version_id, object_paths
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'dataset_version_id', dataset_version_id,
    'object_paths', object_paths
  )), '[]'::jsonb) into result
  from queued;
  return result;
end;
$$;

create or replace function public.list_upload_cleanup_outbox(
  p_limit integer default 100
) returns jsonb
language sql
security definer
set search_path = ''
stable
as $$
  select coalesce(jsonb_agg(jsonb_build_object(
    'dataset_version_id', dataset_version_id,
    'object_paths', object_paths
  ) order by created_at), '[]'::jsonb)
  from (
    select cleanup.* from public.upload_cleanup_outbox cleanup
    where cleanup.completed_at is null and cleanup.next_attempt_at <= now()
      and not exists (
        select 1 from public.remote_executions executions
        where (
            executions.dataset_version_id = cleanup.dataset_version_id
            or executions.run_id =
              private.dataset_output_run_id(cleanup.dataset_version_id)
          )
          and executions.consumed_at is null
          and executions.provider_cancelled_at is null
          and not (
            executions.status in ('succeeded', 'failed')
            and executions.cancellation_requested_at is null
          )
      )
    order by cleanup.next_attempt_at, cleanup.created_at
    limit least(greatest(p_limit, 1), 500)
  ) pending;
$$;

create or replace function public.complete_upload_cleanup(
  p_dataset_version_id uuid,
  p_error text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_error is null then
    update public.upload_cleanup_outbox
    set completed_at = now(), last_error = null
    where dataset_version_id = p_dataset_version_id and completed_at is null;
    update public.dataset_versions
    set upload_status = 'cancelled'
    where id = p_dataset_version_id and status = 'failed'
      and upload_status <> 'cancelled';
  else
    update public.upload_cleanup_outbox
    set attempts = attempts + 1, last_error = left(p_error, 500),
      next_attempt_at = now() + pg_catalog.make_interval(
        secs => least(86400, (30 * power(2, least(attempts, 11)))::integer)
      )
    where dataset_version_id = p_dataset_version_id and completed_at is null;
  end if;
  return found or exists (
    select 1 from public.upload_cleanup_outbox
    where dataset_version_id = p_dataset_version_id and completed_at is not null
  );
end;
$$;

revoke all on function public.claim_expired_upload_intents(integer),
  public.list_upload_cleanup_outbox(integer),
  public.complete_upload_cleanup(uuid, text)
  from public, anon, authenticated;
grant execute on function public.claim_expired_upload_intents(integer),
  public.list_upload_cleanup_outbox(integer),
  public.complete_upload_cleanup(uuid, text)
  to service_role;

create or replace function public.list_run_output_cleanup_outbox(
  p_limit integer default 100
) returns jsonb
language sql
security definer
set search_path = ''
stable
as $$
  select coalesce(jsonb_agg(jsonb_build_object(
    'run_id', run_id,
    'dataset_paths', dataset_paths,
    'artifact_paths', artifact_paths
  ) order by next_attempt_at, created_at), '[]'::jsonb)
  from (
    select cleanup.*
    from public.run_output_cleanup_outbox cleanup
    join public.runs on runs.id = cleanup.run_id
    where cleanup.completed_at is null
      and cleanup.next_attempt_at <= now()
      and runs.status in ('failed', 'cancelled')
      and not exists (
        select 1 from public.remote_executions executions
        where executions.run_id = cleanup.run_id
          and executions.consumed_at is null
          and executions.provider_cancelled_at is null
          and not (
            executions.status in ('succeeded', 'failed')
            and executions.cancellation_requested_at is null
          )
      )
    order by cleanup.next_attempt_at, cleanup.created_at
    limit least(greatest(p_limit, 1), 500)
  ) pending;
$$;

create or replace function public.complete_run_output_cleanup(
  p_run_id uuid,
  p_error text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_error is null then
    update public.run_output_cleanup_outbox
    set completed_at = now(), last_error = null
    where run_id = p_run_id and completed_at is null;
  else
    update public.run_output_cleanup_outbox
    set attempts = attempts + 1, last_error = left(p_error, 500),
      next_attempt_at = now() + pg_catalog.make_interval(
        secs => least(86400, (30 * power(2, least(attempts, 11)))::integer)
      )
    where run_id = p_run_id and completed_at is null;
  end if;
  return found or exists (
    select 1 from public.run_output_cleanup_outbox
    where run_id = p_run_id and completed_at is not null
  );
end;
$$;

revoke all on function public.list_run_output_cleanup_outbox(integer),
  public.complete_run_output_cleanup(uuid, text)
  from public, anon, authenticated;
grant execute on function public.list_run_output_cleanup_outbox(integer),
  public.complete_run_output_cleanup(uuid, text)
  to service_role;

create or replace function private.worst_case_run_cost(
  p_compute jsonb,
  p_command_type text default null
)
returns numeric
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  cpu_rate numeric;
  memory_rate numeric;
  gpu_rate numeric := 0;
  cpu_value numeric := coalesce((p_compute ->> 'cpu')::numeric, 2);
  memory_value numeric := coalesce((p_compute ->> 'memory_mb')::numeric, 2048) / 1024;
  gpu_value text := coalesce(nullif(p_compute ->> 'gpu', ''), 'none');
  gpu_count_value integer;
  timeout_value integer := coalesce((p_compute ->> 'timeout_seconds')::integer, 600);
begin
  gpu_count_value := case when gpu_value = 'none' then 0
    else coalesce((p_compute ->> 'gpu_count')::integer, 1) end;
  select usd_per_unit_second into cpu_rate
  from public.compute_resource_prices
  where resource_type = 'cpu' and resource_name = 'physical-core'
  order by effective_at desc limit 1;
  select usd_per_unit_second into memory_rate
  from public.compute_resource_prices
  where resource_type = 'memory' and resource_name = 'gib'
  order by effective_at desc limit 1;
  if gpu_value <> 'none' then
    select usd_per_unit_second into gpu_rate
    from public.compute_resource_prices
    where resource_type = 'gpu' and resource_name = gpu_value
    order by effective_at desc limit 1;
  end if;
  if cpu_rate is null or memory_rate is null or gpu_rate is null then
    raise exception 'Compute pricing is unavailable' using errcode = 'P0002';
  end if;
  return round((
    timeout_value * (
      cpu_value * cpu_rate + memory_value * memory_rate
        + gpu_rate * gpu_count_value
    )
    + case when p_command_type = 'analysis.python'
      then timeout_value * (cpu_rate + memory_rate) else 0 end
    + case when p_command_type in ('training.start', 'prediction.batch')
      then timeout_value * (cpu_rate + memory_rate) else 0 end
    + case when p_command_type = 'connector.import'
      then least(timeout_value, 600) * (2 * cpu_rate + 4 * memory_rate)
      else 0 end
    + case when p_command_type = 'dataset.transform'
      then least(timeout_value, 600) * (2 * cpu_rate + 2 * memory_rate)
      else 0 end
  ) * 1.05, 6);
end;
$$;

revoke all on function private.worst_case_run_cost(jsonb, text)
  from public, anon, authenticated;

create or replace function private.enforce_run_budget()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  target_workspace_id uuid;
begin
  select projects.workspace_id into target_workspace_id
  from public.projects where id = new.project_id;
  if target_workspace_id is null then
    raise exception 'Run workspace is unavailable' using errcode = '22023';
  end if;
  new.cost_estimate_usd := case
    when new.command_type in (
      'analysis.python', 'dataset.transform', 'training.start',
      'prediction.batch', 'connector.import'
    ) then private.worst_case_run_cost(new.compute_profile, new.command_type)
    when new.command_type = 'connector.action' then 0.01
    else 0.05
  end;
  perform private.assert_workspace_budget(target_workspace_id, new.cost_estimate_usd);
  return new;
end;
$$;

revoke all on function private.enforce_run_budget()
  from public, anon, authenticated;

create or replace function private.set_run_approval_estimate()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  select coalesce(runs.cost_estimate_usd, 0)
  into new.estimated_cost_usd
  from public.runs where id = new.run_id;
  return new;
end;
$$;

revoke all on function private.set_run_approval_estimate()
  from public, anon, authenticated;
create trigger set_run_approval_estimate
before insert on public.run_approvals
for each row execute function private.set_run_approval_estimate();

create or replace function public.record_run_compute_usage(
  p_run_id uuid,
  p_runtime_ms bigint,
  p_child_runtime_ms bigint
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  target public.runs%rowtype;
  target_workspace_id uuid;
  cpu_rate numeric;
  memory_rate numeric;
  gpu_rate numeric := 0;
  cpu_value numeric;
  memory_value numeric;
  gpu_value text;
  gpu_count_value integer;
  seconds_value numeric;
  child_seconds_value numeric;
  provider_cost numeric;
  retail_cost numeric;
  billed_cost numeric;
  entitlement record;
  existing public.run_compute_usage%rowtype;
  run_category text;
begin
  if p_runtime_ms < 0 or p_child_runtime_ms < 0 then
    raise exception 'Runtime cannot be negative' using errcode = '22023';
  end if;
  select * into target from public.runs where id = p_run_id for update;
  if target.id is null then
    raise exception 'Run does not exist' using errcode = '22023';
  end if;
  if target.command_type not in (
    'analysis.python', 'dataset.transform', 'training.start',
    'prediction.batch', 'connector.import'
  ) or target.started_at is null then
    return jsonb_build_object('cost_usd', 0, 'meter_pending', false);
  end if;
  select * into existing from public.run_compute_usage where run_id = p_run_id;
  if existing.run_id is not null then
    return jsonb_build_object(
      'cost_usd', existing.billed_cost_usd,
      'provider_cost_usd', existing.provider_cost_usd,
      'retail_cost_usd', existing.retail_cost_usd,
      'meter_pending', existing.billed_cost_usd > 0
    );
  end if;

  select workspace_id into target_workspace_id
  from public.projects where id = target.project_id;
  cpu_value := coalesce((target.compute_profile ->> 'cpu')::numeric, 2);
  memory_value := coalesce(
    (target.compute_profile ->> 'memory_mb')::numeric, 2048
  ) / 1024;
  gpu_value := coalesce(target.compute_profile ->> 'gpu', 'none');
  gpu_count_value := case when gpu_value = 'none' then 0 else
    coalesce((target.compute_profile ->> 'gpu_count')::integer, 1) end;
  seconds_value := least(
    p_runtime_ms,
    coalesce((target.compute_profile ->> 'timeout_seconds')::bigint, 600) * 1000
  )::numeric / 1000;
  child_seconds_value := least(
    coalesce(p_child_runtime_ms, case when target.command_type in (
      'analysis.python', 'training.start', 'prediction.batch',
      'connector.import', 'dataset.transform'
    ) then p_runtime_ms else 0 end),
    case when target.command_type in ('connector.import', 'dataset.transform')
      then 600000
      else coalesce(
        (target.compute_profile ->> 'timeout_seconds')::bigint, 600
      ) * 1000 end
  )::numeric / 1000;
  select usd_per_unit_second into cpu_rate
  from public.compute_resource_prices
  where resource_type = 'cpu' and resource_name = 'physical-core'
    and effective_at <= target.started_at
  order by effective_at desc limit 1;
  select usd_per_unit_second into memory_rate
  from public.compute_resource_prices
  where resource_type = 'memory' and resource_name = 'gib'
    and effective_at <= target.started_at
  order by effective_at desc limit 1;
  if gpu_value <> 'none' then
    select usd_per_unit_second into gpu_rate
    from public.compute_resource_prices
    where resource_type = 'gpu' and resource_name = gpu_value
      and effective_at <= target.started_at
    order by effective_at desc limit 1;
  end if;
  if cpu_rate is null or memory_rate is null or gpu_rate is null then
    raise exception 'Compute pricing is unavailable' using errcode = 'P0002';
  end if;

  provider_cost := round(case target.command_type
    when 'analysis.python' then
      seconds_value * (cpu_rate + memory_rate)
      + child_seconds_value * (
        cpu_value * cpu_rate + memory_value * memory_rate
          + gpu_rate * gpu_count_value
      )
    when 'training.start' then
      seconds_value * (cpu_rate + memory_rate)
      + child_seconds_value * (
        cpu_value * cpu_rate + memory_value * memory_rate
          + gpu_rate * gpu_count_value
      )
    when 'prediction.batch' then
      seconds_value * (cpu_rate + memory_rate)
      + child_seconds_value * (
        cpu_value * cpu_rate + memory_value * memory_rate
          + gpu_rate * gpu_count_value
      )
    when 'connector.import' then
      seconds_value * (
        cpu_value * cpu_rate + memory_value * memory_rate
          + gpu_rate * gpu_count_value
      ) + child_seconds_value * (2 * cpu_rate + 4 * memory_rate)
    when 'dataset.transform' then
      seconds_value * (
        cpu_value * cpu_rate + memory_value * memory_rate
          + gpu_rate * gpu_count_value
      ) + child_seconds_value * (2 * cpu_rate + 2 * memory_rate)
    else seconds_value * (
      cpu_value * cpu_rate + memory_value * memory_rate
        + gpu_rate * gpu_count_value
    ) end, 9);
  retail_cost := round(provider_cost * 1.05, 9);
  select plan, subscription_status, stripe_customer_id into entitlement
  from public.account_entitlements where user_id = target.actor_id;
  billed_cost := case
    when entitlement.plan = 'pro'
      and entitlement.subscription_status in ('active', 'trialing')
      and entitlement.stripe_customer_id is not null
    then retail_cost else 0 end;

  insert into public.run_compute_usage (
    run_id, workspace_id, project_id, actor_id, runtime_ms, cpu_cores,
    memory_gib, gpu, gpu_count, provider_cost_usd, retail_cost_usd,
    billed_cost_usd, terminal_status, price_snapshot
  ) values (
    target.id, target_workspace_id, target.project_id, target.actor_id,
    p_runtime_ms, cpu_value, memory_value, gpu_value, gpu_count_value,
    provider_cost, retail_cost, billed_cost,
    case when target.status in ('succeeded', 'failed', 'cancelled')
      then target.status end,
    jsonb_build_object(
      'effective_at', target.started_at,
      'cpu_usd_per_core_second', cpu_rate,
      'memory_usd_per_gib_second', memory_rate,
      'gpu_usd_per_second', gpu_rate,
      'gpu_count', gpu_count_value,
      'child_runtime_ms', p_child_runtime_ms,
      'wrapper_profile', case target.command_type
        when 'analysis.python' then '{"cpu":1,"memory_gib":1}'::jsonb
        when 'training.start' then '{"cpu":1,"memory_gib":1}'::jsonb
        when 'prediction.batch' then '{"cpu":1,"memory_gib":1}'::jsonb
        else target.compute_profile end,
      'child_profile', case target.command_type
        when 'analysis.python' then target.compute_profile
        when 'training.start' then target.compute_profile
        when 'prediction.batch' then target.compute_profile
        when 'connector.import' then '{"cpu":2,"memory_gib":4}'::jsonb
        when 'dataset.transform' then '{"cpu":2,"memory_gib":2}'::jsonb
        else null end,
      'margin_rate', 0.05,
      'source_url', 'https://modal.com/pricing'
    )
  );
  update public.runs set input_cost_usd = billed_cost
  where id = target.id;
  if billed_cost > 0 then
    insert into public.billing_usage_outbox (
      run_id, stripe_customer_id, amount_microusd
    ) values (
      target.id, entitlement.stripe_customer_id,
      greatest(1, round(billed_cost * 1000000)::bigint)
    ) on conflict (run_id) do nothing;
  end if;
  if target.status in ('succeeded', 'failed', 'cancelled') then
    run_category := case
      when target.command_type = 'training.start' then 'training'
      when target.command_type = 'prediction.batch' then 'inference'
      when target.command_type = 'connector.import' then 'connector'
      else 'analysis' end;
    insert into public.usage_ledger (
      workspace_id, project_id, run_id, category, quantity, unit, cost_usd
    ) values (
      target_workspace_id, target.project_id, target.id, run_category,
      1, 'run', retail_cost
    ) on conflict (run_id, category, unit) do nothing;
  end if;
  return jsonb_build_object(
    'cost_usd', billed_cost,
    'provider_cost_usd', provider_cost,
    'retail_cost_usd', retail_cost,
    'meter_pending', billed_cost > 0
  );
end;
$$;

revoke all on function public.record_run_compute_usage(uuid, bigint, bigint)
  from public, anon, authenticated;
grant execute on function public.record_run_compute_usage(uuid, bigint, bigint)
  to service_role;

create or replace function public.record_run_compute_usage(
  p_run_id uuid,
  p_runtime_ms bigint
) returns jsonb
language sql
security definer
set search_path = ''
as $$
  select public.record_run_compute_usage(p_run_id, p_runtime_ms, null);
$$;

revoke all on function public.record_run_compute_usage(uuid, bigint)
  from public, anon, authenticated;
grant execute on function public.record_run_compute_usage(uuid, bigint)
  to service_role;

create or replace function public.record_dataset_ingestion_compute_usage(
  p_dataset_version_id uuid,
  p_runtime_ms bigint,
  p_terminal_status text,
  p_child_runtime_ms bigint default null
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  target record;
  cpu_rate numeric;
  memory_rate numeric;
  seconds_value numeric;
  child_seconds_value numeric;
  provider_cost numeric;
  retail_cost numeric;
  existing public.dataset_ingestion_compute_usage%rowtype;
begin
  if p_runtime_ms < 0 or p_child_runtime_ms < 0
    or p_terminal_status not in ('succeeded', 'failed', 'cancelled') then
    raise exception 'Invalid ingestion compute usage' using errcode = '22023';
  end if;
  select dataset_versions.id, datasets.project_id, projects.workspace_id,
    coalesce(dataset_versions.ingestion_started_at, dataset_versions.created_at) as started_at
  into target
  from public.dataset_versions
  join public.datasets on datasets.id = dataset_versions.dataset_id
  join public.projects on projects.id = datasets.project_id
  where dataset_versions.id = p_dataset_version_id;
  if target.id is null then
    raise exception 'Dataset version does not exist' using errcode = '22023';
  end if;
  select * into existing from public.dataset_ingestion_compute_usage
  where dataset_version_id = p_dataset_version_id;
  if existing.dataset_version_id is not null then
    return jsonb_build_object(
      'provider_cost_usd', existing.provider_cost_usd,
      'retail_cost_usd', existing.retail_cost_usd
    );
  end if;
  select usd_per_unit_second into cpu_rate
  from public.compute_resource_prices
  where resource_type = 'cpu' and resource_name = 'physical-core'
    and effective_at <= target.started_at
  order by effective_at desc limit 1;
  select usd_per_unit_second into memory_rate
  from public.compute_resource_prices
  where resource_type = 'memory' and resource_name = 'gib'
    and effective_at <= target.started_at
  order by effective_at desc limit 1;
  if cpu_rate is null or memory_rate is null then
    raise exception 'Compute pricing is unavailable' using errcode = 'P0002';
  end if;
  seconds_value := least(p_runtime_ms, 1200000)::numeric / 1000;
  child_seconds_value := least(
    coalesce(p_child_runtime_ms, p_runtime_ms), 900000
  )::numeric / 1000;
  provider_cost := round(
    seconds_value * (2 * cpu_rate + 2 * memory_rate)
      + child_seconds_value * (2 * cpu_rate + 2 * memory_rate), 9
  );
  retail_cost := round(provider_cost * 1.05, 9);
  insert into public.dataset_ingestion_compute_usage (
    dataset_version_id, workspace_id, project_id, runtime_ms,
    provider_cost_usd, retail_cost_usd, terminal_status, price_snapshot
  ) values (
    p_dataset_version_id, target.workspace_id, target.project_id, p_runtime_ms,
    provider_cost, retail_cost, p_terminal_status,
    jsonb_build_object(
      'effective_at', target.started_at,
      'cpu_cores', 2,
      'memory_gib', 2,
      'child_runtime_ms', p_child_runtime_ms,
      'child_cpu_cores', 2,
      'child_memory_gib', 2,
      'cpu_usd_per_core_second', cpu_rate,
      'memory_usd_per_gib_second', memory_rate,
      'margin_rate', 0.05,
      'source_url', 'https://modal.com/pricing'
    )
  );
  insert into public.usage_ledger (
    workspace_id, project_id, dataset_version_id, category,
    quantity, unit, cost_usd
  ) values (
    target.workspace_id, target.project_id, p_dataset_version_id, 'ingestion',
    1, 'job', retail_cost
  ) on conflict (dataset_version_id, category, unit) where dataset_version_id is not null
    do nothing;
  return jsonb_build_object(
    'provider_cost_usd', provider_cost,
    'retail_cost_usd', retail_cost
  );
end;
$$;

revoke all on function public.record_dataset_ingestion_compute_usage(
  uuid, bigint, text, bigint
) from public, anon, authenticated;
grant execute on function public.record_dataset_ingestion_compute_usage(
  uuid, bigint, text, bigint
) to service_role;

create or replace function public.consume_remote_execution(
  p_completion_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  target public.remote_executions%rowtype;
  usage jsonb;
  completed boolean;
  meter_runtime bigint;
begin
  select * into target from public.remote_executions
  where completion_token = p_completion_token for update;
  if target.completion_token is null then return false; end if;
  if target.consumed_at is not null then return true; end if;
  if target.cancellation_requested_at is not null then return false; end if;
  if target.status not in ('succeeded', 'failed') then return false; end if;

  meter_runtime := coalesce(target.runtime_ms, greatest(0, floor(extract(epoch from (
    now() - coalesce(target.dispatch_started_at, target.created_at)
  )) * 1000)::bigint));

  if target.status = 'failed' then
    if target.run_id is not null then
      usage := public.record_run_compute_usage(target.run_id, meter_runtime);
      perform public.fail_run(target.run_id, 'remote_execution',
        coalesce(target.error_message, 'Remote execution failed.'));
      update public.run_compute_usage set terminal_status = 'failed'
      where run_id = target.run_id;
    else
      usage := public.record_dataset_ingestion_compute_usage(
        target.dataset_version_id, meter_runtime, 'failed'
      );
      perform public.fail_dataset_ingestion(target.dataset_version_id,
        'Dataset ingestion failed.', 'internal');
    end if;
  elsif target.execution_kind = 'dataset.ingestion' then
    usage := public.record_dataset_ingestion_compute_usage(
      target.dataset_version_id, meter_runtime, 'succeeded',
      nullif(target.result ->> 'child_runtime_ms', '')::bigint
    );
    completed := public.finalize_dataset_ingestion(
      target.dataset_version_id, target.result -> 'profile', target.result -> 'preview'
    );
    if not completed then return false; end if;
  elsif target.execution_kind = 'dataset.transform' then
    usage := public.record_run_compute_usage(
      target.run_id, meter_runtime,
      nullif(target.result ->> 'child_runtime_ms', '')::bigint
    );
    completed := public.finalize_transform_run(
      target.run_id, target.result -> 'profile', target.result -> 'preview'
    );
    if not completed then return false; end if;
    update public.run_compute_usage set terminal_status = 'succeeded'
    where run_id = target.run_id;
  else
    if target.execution_kind in (
      'analysis.python', 'training.start', 'prediction.batch', 'connector.import'
    ) then
      usage := public.record_run_compute_usage(
        target.run_id, meter_runtime,
        nullif(target.result ->> 'child_runtime_ms', '')::bigint
      );
      target.result := jsonb_set(
        target.result, '{cost_usd}', coalesce(usage -> 'cost_usd', '0'::jsonb), true
      );
    end if;
    completed := public.complete_product_run_v2(target.run_id, target.result);
    if not completed then return false; end if;
    update public.run_compute_usage set terminal_status = 'succeeded'
    where run_id = target.run_id;
  end if;

  update public.remote_executions set consumed_at = now(), updated_at = now()
  where completion_token = p_completion_token;
  return true;
end;
$$;

create or replace function public.expire_remote_execution(
  p_completion_token uuid
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  target public.remote_executions%rowtype;
  meter_runtime bigint;
begin
  select * into target from public.remote_executions
  where completion_token = p_completion_token for update;
  if target.completion_token is null or target.consumed_at is not null then
    return null;
  end if;
  if target.cancellation_requested_at is null then
    if target.status not in ('prepared', 'running') or target.expires_at > now() then
      return null;
    end if;
    meter_runtime := greatest(0, floor(extract(epoch from (
      now() - coalesce(target.dispatch_started_at, target.created_at)
    )) * 1000)::bigint);
    if target.run_id is not null then
      perform public.record_run_compute_usage(target.run_id, meter_runtime);
      perform public.fail_run(target.run_id, 'timeout', 'Remote execution timed out.');
      update public.run_compute_usage set terminal_status = 'failed'
      where run_id = target.run_id;
    else
      perform public.record_dataset_ingestion_compute_usage(
        target.dataset_version_id, meter_runtime, 'failed'
      );
      perform public.fail_dataset_ingestion(target.dataset_version_id,
        'Dataset ingestion timed out.', 'internal');
    end if;
    update public.remote_executions set status = 'failed',
      error_message = 'Remote execution timed out.', cancellation_requested_at = now(),
      updated_at = now() where completion_token = p_completion_token;
  end if;
  return jsonb_build_object(
    'completion_token', target.completion_token,
    'external_execution_id', target.external_execution_id,
    'child_execution_id', target.child_execution_id,
    'execution_kind', target.execution_kind,
    'run_id', target.run_id,
    'dataset_version_id', target.dataset_version_id
  );
end;
$$;

create or replace function public.acknowledge_remote_cancellation(
  p_completion_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  target public.remote_executions%rowtype;
  meter_runtime bigint;
begin
  select * into target from public.remote_executions
  where completion_token = p_completion_token for update;
  if target.completion_token is null then return false; end if;
  if target.provider_cancelled_at is not null then return true; end if;
  if target.cancellation_requested_at is null or target.consumed_at is not null
    or (target.external_execution_id is null and now() < target.expires_at + interval '5 minutes') then
    return false;
  end if;
  meter_runtime := greatest(0, floor(extract(epoch from (
    case when target.external_execution_id is null
      then target.cancellation_requested_at else now() end
      - coalesce(target.dispatch_started_at, target.created_at)
  )) * 1000)::bigint);
  if target.run_id is not null then
    perform public.record_run_compute_usage(target.run_id, meter_runtime);
    update public.run_compute_usage set terminal_status = 'cancelled'
    where run_id = target.run_id;
  elsif target.dataset_version_id is not null then
    perform public.record_dataset_ingestion_compute_usage(
      target.dataset_version_id, meter_runtime, 'cancelled'
    );
  end if;
  update public.remote_executions set provider_cancelled_at = now(),
    consumed_at = now(), updated_at = now()
  where completion_token = p_completion_token;
  return true;
end;
$$;

revoke all on function public.consume_remote_execution(uuid),
  public.expire_remote_execution(uuid),
  public.acknowledge_remote_cancellation(uuid)
  from public, anon, authenticated;
grant execute on function public.consume_remote_execution(uuid),
  public.expire_remote_execution(uuid),
  public.acknowledge_remote_cancellation(uuid)
  to service_role;

create or replace function private.record_terminal_run()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  target_workspace_id uuid;
  run_category text;
  metered_cost numeric;
begin
  if old.status = new.status or new.status not in ('succeeded', 'failed', 'cancelled') then
    return new;
  end if;
  if new.status in ('failed', 'cancelled') then
    -- A transform output is created before remote execution. Never leave it in
    -- processing after the run becomes terminal: failing the row also invokes
    -- the durable object-cleanup outbox trigger.
    update public.dataset_versions
    set status = 'failed', upload_status = 'cancelling',
      error_message = coalesce(
        error_message,
        case when new.status = 'cancelled'
          then 'Transformation was cancelled'
          else 'Transformation failed' end
      ),
      updated_at = now()
    where id = (
      select requests.output_version_id
      from public.dataset_transform_requests requests
      where requests.run_id = new.id
    ) and status = 'processing';
    update public.dataset_output_reservations
    set status = 'released', settled_at = now()
    where run_id = new.id and status = 'reserved';
  else
    update public.run_output_cleanup_outbox
    set completed_at = now(), last_error = null
    where run_id = new.id and completed_at is null;
  end if;
  select workspace_id into target_workspace_id
  from public.projects where id = new.project_id;
  run_category := case
    when new.command_type = 'training.start' then 'training'
    when new.command_type in (
      'deployment.promote', 'model.register', 'prediction.batch'
    ) then 'inference'
    when new.command_type in ('connector.import', 'connector.action') then 'connector'
    else 'analysis' end;

  if new.status = 'succeeded' then
    insert into public.provenance_manifests (
      project_id, run_id, manifest, checksum_sha256
    ) values (
      new.project_id, new.id,
      jsonb_build_object(
        'command', jsonb_build_object('type', new.command_type, 'payload', new.command_payload),
        'environment', jsonb_build_object('executor', 'inngest', 'run_id', new.id),
        'inputs', new.command_payload,
        'outputs', '[]'::jsonb
      ),
      encode(extensions.digest(convert_to(
        jsonb_build_object('type', new.command_type, 'payload', new.command_payload)::text,
        'UTF8'
      ), 'sha256'), 'hex')
    ) on conflict (run_id) do nothing;
  end if;

  select retail_cost_usd into metered_cost
  from public.run_compute_usage where run_id = new.id;
  if new.status = 'succeeded' or metered_cost is not null then
    insert into public.usage_ledger (
      workspace_id, project_id, run_id, category, quantity, unit, cost_usd
    ) values (
      target_workspace_id, new.project_id, new.id, run_category, 1, 'run',
      coalesce(metered_cost,
        coalesce(new.input_cost_usd, 0) + coalesce(new.output_cost_usd, 0))
    ) on conflict (run_id, category, unit) do nothing;
  end if;

  update public.run_compute_usage set terminal_status = new.status
  where run_id = new.id;

  insert into public.notification_outbox (
    workspace_id, user_id, event_key, template, payload
  )
  select target_workspace_id, members.user_id,
    new.id::text || ':' || new.status,
    'run_' || new.status,
    jsonb_build_object(
      'run_id', new.id,
      'project_id', new.project_id,
      'command_type', new.command_type
    )
  from public.workspace_members members
  left join public.notification_preferences preferences
    on preferences.workspace_id = members.workspace_id
      and preferences.user_id = members.user_id
  where members.workspace_id = target_workspace_id
    and case when new.status = 'succeeded'
      then coalesce(preferences.run_succeeded, true)
      else coalesce(preferences.run_failed, true) end
  on conflict (workspace_id, user_id, event_key) do nothing;
  return new;
end;
$$;

revoke all on function private.record_terminal_run()
  from public, anon, authenticated;

-- Bring work accepted before this migration under the same launch invariants.
-- The migration aborts rather than allowing already-queued work to bypass a
-- hard budget or account quota.
update public.dataset_versions
set upload_expires_at = coalesce(upload_expires_at, created_at + interval '1 hour'),
  compute_cost_estimate_usd = private.worst_case_ingestion_cost()
where status = 'processing' and upload_status = 'pending';

update public.dataset_versions
set compute_cost_estimate_usd = private.worst_case_ingestion_cost()
where status = 'processing' and upload_status = 'uploaded'
  and not exists (
    select 1 from public.dataset_transform_requests requests
    where requests.output_version_id = dataset_versions.id
  );

insert into public.upload_cleanup_outbox (dataset_version_id, object_paths)
select id, to_jsonb(array_remove(array[
  nullif(source_path, ''), nullif(normalized_path, ''),
  nullif(distribution_path, ''),
  nullif(regexp_replace(normalized_path, '/[^/]+$', '/distributions.json'), '')
], null))
from public.dataset_versions
where status = 'failed' and upload_status <> 'cancelled'
on conflict (dataset_version_id) do nothing;

update public.runs
set cost_estimate_usd = private.worst_case_run_cost(compute_profile, command_type)
where status in ('queued', 'waiting_approval', 'running')
  and command_type in (
    'analysis.python', 'dataset.transform', 'training.start',
    'prediction.batch', 'connector.import'
  );

update public.run_approvals
set estimated_cost_usd = runs.cost_estimate_usd
from public.runs
where runs.id = run_approvals.run_id
  and runs.status = 'waiting_approval';

insert into public.dataset_output_reservations (
  run_id, workspace_id, reserved_bytes
)
select runs.id, projects.workspace_id, 52428800
from public.runs
join public.projects on projects.id = runs.project_id
where runs.status in ('queued', 'waiting_approval', 'running')
  and runs.command_type in (
    'dataset.transform', 'prediction.batch', 'connector.import'
  )
on conflict (run_id) do nothing;

insert into public.run_output_cleanup_outbox (
  run_id, dataset_paths, artifact_paths
)
select runs.id,
  to_jsonb(array[
    runs.project_id::text || '/batch/' || runs.id::text || '/normalized.parquet',
    runs.project_id::text || '/batch/' || runs.id::text || '/distributions.json'
  ]),
  to_jsonb(array[
    runs.project_id::text || '/' || runs.id::text || '/predictions.parquet'
  ])
from public.runs
where runs.status in ('queued', 'waiting_approval', 'running')
  and runs.command_type = 'prediction.batch'
on conflict (run_id) do nothing;

insert into public.run_output_cleanup_outbox (
  run_id, dataset_paths, artifact_paths
)
select runs.id, '[]'::jsonb, to_jsonb(array[
  runs.project_id::text || '/' || runs.id::text || '/model.tar.gz',
  runs.project_id::text || '/' || runs.id::text || '/metrics.json',
  runs.project_id::text || '/' || runs.id::text || '/training.jsonl'
])
from public.runs
where runs.status in ('queued', 'waiting_approval', 'running')
  and runs.command_type = 'training.start'
on conflict (run_id) do nothing;

insert into public.run_output_cleanup_outbox (
  run_id, dataset_paths, artifact_paths
)
select runs.id,
  to_jsonb(array[
    runs.project_id::text || '/connector/' || runs.id::text || '/normalized.parquet',
    runs.project_id::text || '/connector/' || runs.id::text || '/distributions.json'
  ]),
  to_jsonb(array[
    runs.project_id::text || '/' || runs.id::text || '/connector.parquet'
  ])
from public.runs
where runs.status in ('queued', 'waiting_approval', 'running')
  and runs.command_type = 'connector.import'
on conflict (run_id) do nothing;

do $$
declare
  owner_id uuid;
  limits jsonb;
  daily_jobs bigint;
  daily_bytes numeric;
  stored_bytes numeric;
  active_jobs bigint;
  workspace_id uuid;
begin
  for owner_id in
    select distinct private.workspace_billing_owner(workspaces.id)
    from public.workspaces
  loop
    if owner_id is null then continue; end if;
    limits := private.account_launch_limits(owner_id);

    select count(*), coalesce(sum(dataset_versions.source_size_bytes), 0)
    into daily_jobs, daily_bytes
    from public.dataset_versions
    join public.datasets on datasets.id = dataset_versions.dataset_id
    join public.projects on projects.id = datasets.project_id
    where private.workspace_billing_owner(projects.workspace_id) = owner_id
      and dataset_versions.created_at >= date_trunc('day', now())
      and dataset_versions.upload_key is not null;
    select daily_jobs + count(*), daily_bytes + coalesce(sum(reserved_bytes), 0)
    into daily_jobs, daily_bytes
    from public.dataset_output_reservations reservation
    where private.workspace_billing_owner(reservation.workspace_id) = owner_id
      and created_at >= date_trunc('day', now());

    select coalesce(sum(case
        when dataset_versions.source_path is distinct from dataset_versions.normalized_path
        then dataset_versions.source_size_bytes + dataset_versions.size_bytes
        else dataset_versions.size_bytes end), 0),
      count(*) filter (
        where dataset_versions.status = 'processing'
          and dataset_versions.upload_status in ('pending', 'uploaded')
          and not exists (
            select 1 from public.dataset_output_reservations reservation
            where reservation.run_id =
                private.dataset_output_run_id(dataset_versions.id)
              and reservation.status = 'reserved'
          )
      )
    into stored_bytes, active_jobs
    from public.dataset_versions
    join public.datasets on datasets.id = dataset_versions.dataset_id
    join public.projects on projects.id = datasets.project_id
    where private.workspace_billing_owner(projects.workspace_id) = owner_id
      and dataset_versions.upload_status <> 'cancelled';
    select stored_bytes + coalesce(sum(reserved_bytes), 0),
      active_jobs + count(*)
    into stored_bytes, active_jobs
    from public.dataset_output_reservations reservation
    where private.workspace_billing_owner(reservation.workspace_id) = owner_id
      and reservation.status = 'reserved';

    if daily_jobs > (limits ->> 'daily_ingestion_jobs')::bigint
      or daily_bytes > (limits ->> 'daily_ingestion_bytes')::numeric
      or stored_bytes > (limits ->> 'account_storage_bytes')::numeric
      or active_jobs > (limits ->> 'concurrent_ingestions')::bigint then
      raise exception 'Existing dataset work exceeds launch account quotas'
        using errcode = 'P0001';
    end if;
  end loop;

  for workspace_id in
    select distinct projects.workspace_id
    from public.runs
    join public.projects on projects.id = runs.project_id
    where runs.status in ('queued', 'waiting_approval', 'running')
    union
    select distinct projects.workspace_id
    from public.dataset_versions
    join public.datasets on datasets.id = dataset_versions.dataset_id
    join public.projects on projects.id = datasets.project_id
    where dataset_versions.status = 'processing'
      and dataset_versions.upload_status in ('pending', 'uploaded')
  loop
    perform private.assert_workspace_budget(workspace_id, 0);
  end loop;
end;
$$;
