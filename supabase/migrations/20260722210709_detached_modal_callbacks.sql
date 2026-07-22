-- Durable hand-off between short-lived Inngest/FastAPI invocations and Modal.
-- Results remain private and are consumed transactionally by a service-only RPC.
alter function public.set_updated_at() set search_path = '';

create table public.remote_executions (
  completion_token uuid primary key,
  run_id uuid unique references public.runs(id) on delete cascade,
  dataset_version_id uuid unique references public.dataset_versions(id) on delete cascade,
  execution_kind text not null check (execution_kind in (
    'dataset.ingestion', 'dataset.transform', 'analysis.python',
    'training.start', 'prediction.batch', 'connector.import'
  )),
  external_execution_id text,
  child_execution_id text,
  dispatch_started_at timestamptz,
  cancellation_requested_at timestamptz,
  provider_cancelled_at timestamptz,
  status text not null default 'prepared' check (status in (
    'prepared', 'running', 'succeeded', 'failed'
  )),
  result jsonb,
  runtime_ms bigint check (runtime_ms >= 0),
  error_message text,
  expires_at timestamptz not null,
  callback_sent_at timestamptz,
  consumed_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check ((run_id is not null)::integer + (dataset_version_id is not null)::integer = 1),
  check (external_execution_id is null or length(external_execution_id) between 1 and 500),
  check (child_execution_id is null or length(child_execution_id) between 1 and 500),
  check (result is null or jsonb_typeof(result) = 'object'),
  check (error_message is null or length(error_message) <= 500)
);

create index remote_executions_completion_outbox_idx
  on public.remote_executions(updated_at)
  where status in ('succeeded', 'failed') and consumed_at is null;

alter table public.remote_executions enable row level security;
revoke all on table public.remote_executions from public, anon, authenticated;
grant select, insert, update, delete on table public.remote_executions to service_role;

create or replace function public.prepare_remote_execution(
  p_completion_token uuid,
  p_execution_kind text,
  p_timeout_seconds integer,
  p_run_id uuid default null,
  p_dataset_version_id uuid default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare target_active boolean;
begin
  if p_timeout_seconds not between 1 and 3600
    or p_execution_kind not in (
      'dataset.ingestion', 'dataset.transform', 'analysis.python',
      'training.start', 'prediction.batch', 'connector.import'
    )
    or ((p_run_id is not null)::integer + (p_dataset_version_id is not null)::integer) <> 1 then
    raise exception 'Invalid remote execution request' using errcode = '22023';
  end if;

  if p_run_id is not null then
    perform 1 from public.runs where id = p_run_id and status = 'running'
      for update;
    target_active := found;
  else
    perform 1 from public.dataset_versions
      where id = p_dataset_version_id and status = 'processing' for update;
    target_active := found;
  end if;
  if not target_active then return false; end if;

  insert into public.remote_executions (
    completion_token, run_id, dataset_version_id, execution_kind, expires_at
  ) values (
    p_completion_token, p_run_id, p_dataset_version_id, p_execution_kind,
    now() + make_interval(secs => p_timeout_seconds)
  ) on conflict (completion_token) do nothing;

  return exists(select 1 from public.remote_executions
    where completion_token = p_completion_token
      and run_id is not distinct from p_run_id
      and dataset_version_id is not distinct from p_dataset_version_id
      and execution_kind = p_execution_kind
      and status in ('prepared', 'running'));
end;
$$;

create or replace function public.claim_remote_dispatch(p_completion_token uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.remote_executions set dispatch_started_at = now(), updated_at = now()
  where completion_token = p_completion_token and dispatch_started_at is null
    and status = 'prepared' and consumed_at is null
    and cancellation_requested_at is null;
  return found;
end;
$$;

create or replace function public.register_remote_execution(
  p_completion_token uuid,
  p_external_execution_id text
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare target public.remote_executions%rowtype;
begin
  if p_external_execution_id is null
    or length(p_external_execution_id) not between 1 and 500 then
    raise exception 'Invalid external execution' using errcode = '22023';
  end if;
  select * into target from public.remote_executions
    where completion_token = p_completion_token for update;
  if target.completion_token is null then return false; end if;
  if target.dispatch_started_at is null then return false; end if;
  if target.external_execution_id is not null then
    return target.external_execution_id = p_external_execution_id;
  end if;
  if target.consumed_at is not null and target.status <> 'succeeded' then
    return false;
  end if;
  update public.remote_executions set
    external_execution_id = p_external_execution_id,
    status = case when status = 'prepared' then 'running' else status end,
    updated_at = now()
  where completion_token = p_completion_token;
  if target.run_id is not null then
    update public.runs set external_execution_id = p_external_execution_id,
      external_execution_kind = 'function_call', updated_at = now()
    where id = target.run_id and status = 'running';
  end if;
  return true;
end;
$$;

create or replace function public.register_remote_child_execution(
  p_completion_token uuid,
  p_child_execution_id text
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_child_execution_id is null
    or length(p_child_execution_id) not between 1 and 500 then
    raise exception 'Invalid child execution' using errcode = '22023';
  end if;
  update public.remote_executions set child_execution_id = p_child_execution_id,
    updated_at = now()
  where completion_token = p_completion_token
    and child_execution_id is null and cancellation_requested_at is null
    and status in ('prepared', 'running');
  return found or exists(select 1 from public.remote_executions
    where completion_token = p_completion_token
      and child_execution_id = p_child_execution_id);
end;
$$;

create or replace function public.finish_remote_execution(
  p_completion_token uuid,
  p_status text,
  p_result jsonb default null,
  p_runtime_ms bigint default null,
  p_error_message text default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_status not in ('succeeded', 'failed')
    or (p_status = 'succeeded' and (
      jsonb_typeof(p_result) is distinct from 'object' or p_runtime_ms is null
    ))
    or (p_runtime_ms is not null and p_runtime_ms < 0)
    or (p_result is not null and octet_length(p_result::text) > 1048576) then
    raise exception 'Invalid remote execution result' using errcode = '22023';
  end if;
  update public.remote_executions set status = p_status,
    result = case when p_status = 'succeeded' then p_result else null end,
    runtime_ms = p_runtime_ms,
    error_message = case when p_status = 'failed'
      then left(coalesce(p_error_message, 'Remote execution failed.'), 500)
      else null end,
    updated_at = now()
  where completion_token = p_completion_token
    and dispatch_started_at is not null
    and status in ('prepared', 'running') and consumed_at is null;
  return found or exists(select 1 from public.remote_executions
    where completion_token = p_completion_token and status = p_status);
end;
$$;

-- Include fixed-size transform workers in the same provider-cost ledger. Other
-- command types retain their normalized, user-selected compute profile.
create or replace function public.record_run_compute_usage(
  p_run_id uuid, p_runtime_ms bigint
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  target public.runs%rowtype; target_workspace_id uuid;
  cpu_rate numeric; memory_rate numeric; gpu_rate numeric := 0;
  cpu_value numeric; memory_value numeric; gpu_value text;
  gpu_count_value integer; seconds_value numeric;
  provider_cost numeric; retail_cost numeric; billed_cost numeric;
  entitlement record; existing public.run_compute_usage%rowtype;
begin
  if p_runtime_ms < 0 then
    raise exception 'Runtime cannot be negative' using errcode = '22023';
  end if;
  select * into target from public.runs where id = p_run_id for update;
  if target.id is null or target.status <> 'running' then
    raise exception 'Run is not executing' using errcode = '22023';
  end if;
  if target.command_type not in (
    'analysis.python', 'dataset.transform', 'training.start',
    'prediction.batch', 'connector.import'
  ) then
    return jsonb_build_object('cost_usd', 0, 'meter_pending', false);
  end if;
  select * into existing from public.run_compute_usage where run_id = p_run_id;
  if existing.run_id is not null then
    return jsonb_build_object(
      'cost_usd', existing.billed_cost_usd,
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

  provider_cost := round(seconds_value * (
    cpu_value * cpu_rate + memory_value * memory_rate
      + gpu_rate * gpu_count_value
  ), 9);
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
    billed_cost_usd, price_snapshot
  ) values (
    target.id, target_workspace_id, target.project_id, target.actor_id,
    p_runtime_ms, cpu_value, memory_value, gpu_value, gpu_count_value,
    provider_cost, retail_cost, billed_cost,
    jsonb_build_object(
      'effective_at', target.started_at,
      'cpu_usd_per_core_second', cpu_rate,
      'memory_usd_per_gib_second', memory_rate,
      'gpu_usd_per_second', gpu_rate,
      'gpu_count', gpu_count_value,
      'margin_rate', 0.05,
      'source_url', 'https://modal.com/pricing'
    )
  );
  if billed_cost > 0 then
    insert into public.billing_usage_outbox (
      run_id, stripe_customer_id, amount_microusd
    ) values (
      target.id, entitlement.stripe_customer_id,
      greatest(1, round(billed_cost * 1000000)::bigint)
    );
  end if;
  return jsonb_build_object(
    'cost_usd', billed_cost, 'meter_pending', billed_cost > 0
  );
end;
$$;

revoke all on function public.record_run_compute_usage(uuid, bigint)
  from public, anon, authenticated;
grant execute on function public.record_run_compute_usage(uuid, bigint)
  to service_role;

create or replace function public.consume_remote_execution(
  p_completion_token uuid
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare target public.remote_executions%rowtype; usage jsonb; completed boolean;
begin
  select * into target from public.remote_executions
    where completion_token = p_completion_token for update;
  if target.completion_token is null then return false; end if;
  if target.consumed_at is not null then return true; end if;
  if target.cancellation_requested_at is not null then return false; end if;
  if target.status not in ('succeeded', 'failed') then return false; end if;

  if target.status = 'failed' then
    if target.run_id is not null then
      perform public.fail_run(target.run_id, 'remote_execution',
        coalesce(target.error_message, 'Remote execution failed.'));
    else
      perform public.fail_dataset_ingestion(target.dataset_version_id,
        'Dataset ingestion failed.', 'internal');
    end if;
  elsif target.execution_kind = 'dataset.ingestion' then
    completed := public.finalize_dataset_ingestion(
      target.dataset_version_id, target.result -> 'profile', target.result -> 'preview'
    );
    if not completed then return false; end if;
  elsif target.execution_kind = 'dataset.transform' then
    usage := public.record_run_compute_usage(target.run_id, target.runtime_ms);
    completed := public.finalize_transform_run(
      target.run_id, target.result -> 'profile', target.result -> 'preview'
    );
    if not completed then return false; end if;
  else
    if target.execution_kind in (
      'analysis.python', 'training.start', 'prediction.batch', 'connector.import'
    ) then
      usage := public.record_run_compute_usage(target.run_id, target.runtime_ms);
      target.result := jsonb_set(
        target.result, '{cost_usd}', coalesce(usage -> 'cost_usd', '0'::jsonb), true
      );
    end if;
    completed := public.complete_product_run_v2(target.run_id, target.result);
    if not completed then return false; end if;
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
declare target public.remote_executions%rowtype;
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
    update public.remote_executions set status = 'failed',
      error_message = 'Remote execution timed out.', cancellation_requested_at = now(),
      updated_at = now() where completion_token = p_completion_token;
    if target.run_id is not null then
      perform public.fail_run(target.run_id, 'timeout', 'Remote execution timed out.');
    else
      perform public.fail_dataset_ingestion(target.dataset_version_id,
        'Dataset ingestion timed out.', 'internal');
    end if;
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
begin
  update public.remote_executions set provider_cancelled_at = now(),
    consumed_at = now(), updated_at = now()
  where completion_token = p_completion_token and cancellation_requested_at is not null
    and consumed_at is null
    and (external_execution_id is not null or now() >= expires_at + interval '5 minutes');
  return found or exists(select 1 from public.remote_executions
    where completion_token = p_completion_token and provider_cancelled_at is not null);
end;
$$;

create or replace function public.list_remote_completion_outbox(
  p_limit integer default 100
) returns jsonb
language sql
security definer
set search_path = ''
stable
as $$
  select coalesce(jsonb_agg(jsonb_build_object(
    'completion_token', completion_token,
    'run_id', run_id,
    'dataset_version_id', dataset_version_id
  ) order by updated_at), '[]'::jsonb)
  from (select * from public.remote_executions
    where status in ('succeeded', 'failed') and consumed_at is null
      and cancellation_requested_at is null
    order by updated_at limit least(greatest(p_limit, 1), 500)) pending;
$$;

create or replace function public.mark_remote_callback_sent(
  p_completion_token uuid
) returns void
language sql
security definer
set search_path = ''
as $$
  update public.remote_executions set callback_sent_at = now(), updated_at = now()
  where completion_token = p_completion_token;
$$;

create or replace function public.list_expired_remote_executions(
  p_limit integer default 100
) returns jsonb
language sql
security definer
set search_path = ''
stable
as $$
  select coalesce(jsonb_agg(jsonb_build_object(
    'completion_token', completion_token
  ) order by expires_at), '[]'::jsonb)
  from (select * from public.remote_executions
    where status in ('prepared', 'running') and consumed_at is null
      and expires_at <= now()
    order by expires_at limit least(greatest(p_limit, 1), 500)) expired;
$$;

create or replace function public.list_pending_remote_cancellations(
  p_limit integer default 100
) returns jsonb
language sql
security definer
set search_path = ''
stable
as $$
  select coalesce(jsonb_agg(jsonb_build_object(
    'completion_token', completion_token,
    'external_execution_id', external_execution_id,
    'child_execution_id', child_execution_id,
    'can_forget', external_execution_id is null
      and now() >= expires_at + interval '5 minutes'
  ) order by cancellation_requested_at), '[]'::jsonb)
  from (select * from public.remote_executions
    where cancellation_requested_at is not null and provider_cancelled_at is null
      and consumed_at is null
    order by cancellation_requested_at
    limit least(greatest(p_limit, 1), 500)) pending;
$$;

create or replace function public.cancel_persisted_remote_execution(
  p_run_id uuid default null,
  p_dataset_version_id uuid default null
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare target public.remote_executions%rowtype;
begin
  if ((p_run_id is not null)::integer + (p_dataset_version_id is not null)::integer) <> 1 then
    raise exception 'Invalid remote execution target' using errcode = '22023';
  end if;
  select * into target from public.remote_executions
    where run_id is not distinct from p_run_id
      and dataset_version_id is not distinct from p_dataset_version_id
    for update;
  if target.completion_token is null then return null; end if;
  if target.status in ('prepared', 'running') and target.consumed_at is null then
    update public.remote_executions set status = 'failed',
      error_message = 'Remote execution was cancelled.', cancellation_requested_at = now(),
      updated_at = now() where completion_token = target.completion_token;
  end if;
  return jsonb_build_object(
    'completion_token', target.completion_token,
    'external_execution_id', target.external_execution_id,
    'child_execution_id', target.child_execution_id,
    'execution_kind', target.execution_kind
  );
end;
$$;

revoke all on function public.prepare_remote_execution(uuid, text, integer, uuid, uuid),
  public.claim_remote_dispatch(uuid),
  public.register_remote_execution(uuid, text),
  public.register_remote_child_execution(uuid, text),
  public.finish_remote_execution(uuid, text, jsonb, bigint, text),
  public.consume_remote_execution(uuid), public.expire_remote_execution(uuid),
  public.acknowledge_remote_cancellation(uuid),
  public.list_remote_completion_outbox(integer),
  public.mark_remote_callback_sent(uuid),
  public.list_expired_remote_executions(integer),
  public.list_pending_remote_cancellations(integer),
  public.cancel_persisted_remote_execution(uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.prepare_remote_execution(uuid, text, integer, uuid, uuid),
  public.claim_remote_dispatch(uuid),
  public.register_remote_execution(uuid, text),
  public.register_remote_child_execution(uuid, text),
  public.finish_remote_execution(uuid, text, jsonb, bigint, text),
  public.consume_remote_execution(uuid), public.expire_remote_execution(uuid),
  public.acknowledge_remote_cancellation(uuid),
  public.list_remote_completion_outbox(integer),
  public.mark_remote_callback_sent(uuid),
  public.list_expired_remote_executions(integer),
  public.list_pending_remote_cancellations(integer),
  public.cancel_persisted_remote_execution(uuid, uuid)
  to service_role;
