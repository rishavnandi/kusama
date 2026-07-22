-- Billing is account-scoped. Stripe events are applied atomically and admin
-- accounts keep their entitlement even if a stale subscription event arrives.

alter table public.account_entitlements
  drop constraint if exists account_entitlements_plan_check;
alter table public.account_entitlements
  add constraint account_entitlements_plan_check
  check (plan in ('free', 'pro', 'admin'));

alter table public.account_entitlements
  add column if not exists stripe_price_id text,
  add column if not exists current_period_end timestamptz,
  add column if not exists cancel_at_period_end boolean not null default false;

create table public.billing_webhook_events (
  event_id text primary key,
  event_type text not null,
  livemode boolean not null,
  processed_at timestamptz not null default now()
);

alter table public.billing_webhook_events enable row level security;
revoke all on public.billing_webhook_events from public, anon, authenticated;
grant all on public.billing_webhook_events to service_role;

create or replace function private.account_resource_limits(p_user_id uuid)
returns table(plan text, workspace_limit integer, project_limit integer)
language sql
stable
security definer
set search_path = ''
as $$
  select
    case
      when account_entitlements.plan = 'admin' then 'admin'
      when account_entitlements.plan = 'pro'
        and account_entitlements.subscription_status in ('active', 'trialing')
      then 'pro'
      else 'free'
    end,
    case
      when account_entitlements.plan = 'admin' then null
      when account_entitlements.plan = 'pro'
        and account_entitlements.subscription_status in ('active', 'trialing')
      then 5
      else 1
    end,
    case
      when account_entitlements.plan = 'admin' then null
      when account_entitlements.plan = 'pro'
        and account_entitlements.subscription_status in ('active', 'trialing')
      then 5
      else 1
    end
  from (select 1) as fallback
  left join public.account_entitlements
    on account_entitlements.user_id = p_user_id;
$$;

create or replace function public.get_account_entitlement(p_user_id uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  limits record;
  entitlement record;
  workspace_count integer;
  project_count integer;
begin
  if not exists (select 1 from auth.users where users.id = p_user_id) then
    raise exception 'User does not exist' using errcode = '23503';
  end if;
  select * into limits from private.account_resource_limits(p_user_id);
  select * into entitlement
  from public.account_entitlements
  where account_entitlements.user_id = p_user_id;
  select count(*) into workspace_count
  from public.workspaces
  where workspaces.billing_owner_id = p_user_id;
  select count(*) into project_count
  from public.projects
  join public.workspaces on workspaces.id = projects.workspace_id
  where workspaces.billing_owner_id = p_user_id
    and projects.archived_at is null;

  return jsonb_build_object(
    'plan', limits.plan,
    'workspace_limit', limits.workspace_limit,
    'project_limit', limits.project_limit,
    'workspaces_used', workspace_count,
    'projects_used', project_count,
    'subscription_status', coalesce(entitlement.subscription_status, 'inactive'),
    'stripe_customer_id', entitlement.stripe_customer_id,
    'stripe_subscription_id', entitlement.stripe_subscription_id,
    'stripe_price_id', entitlement.stripe_price_id,
    'current_period_end', entitlement.current_period_end,
    'cancel_at_period_end', coalesce(entitlement.cancel_at_period_end, false)
  );
end;
$$;

create or replace function private.account_execution_policy(p_user_id uuid)
returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  select case
    when entitlement.plan = 'admin' then jsonb_build_object(
      'plan', 'admin', 'unlimited', true,
      'daily_runs', null, 'concurrent_runs', null,
      'daily_connector_actions', null,
      'max_runtime_seconds', 3600, 'max_cpu', 16, 'max_memory_mb', 65536,
      'max_gpus', 8,
      'allowed_gpus', jsonb_build_array(
        'none', 'T4', 'L4', 'A10', 'L40S', 'A100-40GB', 'A100-80GB',
        'H100', 'H200', 'B200', 'B300', 'RTX-PRO-6000'
      ),
      'daily_chat_turns', null, 'daily_chat_tokens', null,
      'concurrent_chat_turns', 10, 'max_chat_seconds', 120,
      'max_chat_tokens', 32000
    )
    when entitlement.plan = 'pro'
      and entitlement.subscription_status in ('active', 'trialing')
    then jsonb_build_object(
      'plan', 'pro', 'unlimited', false,
      'daily_runs', 100, 'concurrent_runs', 3,
      'daily_connector_actions', 250,
      'max_runtime_seconds', 3600, 'max_cpu', 16, 'max_memory_mb', 65536,
      'max_gpus', 8,
      'allowed_gpus', jsonb_build_array(
        'none', 'T4', 'L4', 'A10', 'L40S', 'A100-40GB', 'A100-80GB',
        'H100', 'H200', 'B200', 'B300', 'RTX-PRO-6000'
      ),
      'daily_chat_turns', 250, 'daily_chat_tokens', 1000000,
      'concurrent_chat_turns', 3, 'max_chat_seconds', 120,
      'max_chat_tokens', 32000
    )
    else jsonb_build_object(
      'plan', 'free', 'unlimited', false,
      'daily_runs', 5, 'concurrent_runs', 1,
      'daily_connector_actions', 20,
      'max_runtime_seconds', 120, 'max_cpu', 1, 'max_memory_mb', 2048,
      'max_gpus', 0,
      'allowed_gpus', jsonb_build_array('none'),
      'daily_chat_turns', 20, 'daily_chat_tokens', 50000,
      'concurrent_chat_turns', 1, 'max_chat_seconds', 45,
      'max_chat_tokens', 8000
    ) end
  from (select 1) fallback
  left join public.account_entitlements entitlement
    on entitlement.user_id = p_user_id;
$$;

create or replace function private.enforce_actor_execution_policy()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  policy jsonb;
  compute jsonb;
  requested_gpu text;
  requested_gpu_count integer;
  requested_cpu numeric;
  requested_memory integer;
  requested_timeout integer;
  daily_count integer;
  active_count integer;
  unlimited boolean;
begin
  if new.actor_id is null or new.command_type not in (
    'analysis.python', 'training.start', 'prediction.batch',
    'connector.import', 'connector.action'
  ) then
    return new;
  end if;

  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('execution:' || new.actor_id::text, 0)
  );
  select private.account_execution_policy(new.actor_id) into policy;
  unlimited := coalesce((policy ->> 'unlimited')::boolean, false);

  if new.command_type = 'connector.action' then
    select count(*) into daily_count
    from public.runs
    where actor_id = new.actor_id
      and command_type = 'connector.action'
      and created_at >= date_trunc('day', now());
    if not unlimited
      and daily_count >= (policy ->> 'daily_connector_actions')::integer then
      raise exception 'Daily connector action limit reached' using errcode = 'P0001';
    end if;
    new.compute_profile := jsonb_build_object(
      'cpu', 0.25, 'memory_mb', 512, 'gpu', 'none', 'gpu_count', 0,
      'timeout_seconds', 60
    );
    return new;
  end if;

  compute := coalesce(
    new.command_payload #> '{config,compute}',
    new.command_payload -> 'compute',
    '{}'::jsonb
  );
  requested_gpu := coalesce(nullif(compute ->> 'gpu', ''), 'none');
  requested_gpu_count := case
    when requested_gpu = 'none' then 0
    else coalesce((compute ->> 'gpu_count')::integer, 1)
  end;
  requested_cpu := coalesce((compute ->> 'cpu')::numeric, 1);
  requested_memory := coalesce((compute ->> 'memory_mb')::integer, 2048);
  requested_timeout := coalesce(
    (compute ->> 'timeout_seconds')::integer,
    (new.command_payload #>> '{config,search,timeout_seconds}')::integer,
    least(600, (policy ->> 'max_runtime_seconds')::integer)
  );
  if requested_cpu <= 0 or requested_cpu > (policy ->> 'max_cpu')::numeric
    or requested_memory < 512
    or requested_memory > (policy ->> 'max_memory_mb')::integer
    or requested_timeout < 30
    or requested_timeout > (policy ->> 'max_runtime_seconds')::integer
    or requested_gpu_count < 0
    or requested_gpu_count > (policy ->> 'max_gpus')::integer
    or (requested_gpu <> 'none' and requested_gpu_count < 1)
    or (requested_gpu = 'A10' and requested_gpu_count > 4)
    or (requested_gpu = 'RTX-PRO-6000' and requested_gpu_count > 1)
    or not ((policy -> 'allowed_gpus') ? requested_gpu) then
    raise exception 'Compute selection exceeds the account plan'
      using errcode = 'P0001';
  end if;

  select count(*) filter (where created_at >= date_trunc('day', now())),
    count(*) filter (where status in ('queued', 'running'))
  into daily_count, active_count
  from public.runs
  where actor_id = new.actor_id
    and command_type in (
      'analysis.python', 'training.start', 'prediction.batch', 'connector.import'
    );
  if not unlimited and daily_count >= (policy ->> 'daily_runs')::integer then
    raise exception 'Daily compute run limit reached' using errcode = 'P0001';
  end if;
  if not unlimited and active_count >= (policy ->> 'concurrent_runs')::integer then
    raise exception 'Concurrent compute run limit reached' using errcode = 'P0001';
  end if;
  new.compute_profile := jsonb_build_object(
    'cpu', requested_cpu, 'memory_mb', requested_memory,
    'gpu', requested_gpu, 'gpu_count', requested_gpu_count,
    'timeout_seconds', requested_timeout
  );
  return new;
end;
$$;

create or replace function public.get_execution_policy(p_user_id uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  policy jsonb;
  used_runs integer;
  active_runs integer;
  used_connector_actions integer;
  used_turns integer;
  used_tokens bigint;
  active_turns integer;
begin
  select private.account_execution_policy(p_user_id) into policy;
  select count(*) filter (where created_at >= date_trunc('day', now())),
    count(*) filter (where status in ('queued', 'running'))
  into used_runs, active_runs
  from public.runs
  where actor_id = p_user_id
    and command_type in (
      'analysis.python', 'training.start', 'prediction.batch', 'connector.import'
    );
  select count(*) into used_connector_actions
  from public.runs
  where actor_id = p_user_id
    and command_type = 'connector.action'
    and created_at >= date_trunc('day', now());
  select count(*) filter (where created_at >= date_trunc('day', now())),
    coalesce(sum(input_tokens + output_tokens)
      filter (where created_at >= date_trunc('day', now())), 0),
    count(*) filter (where status = 'reserved')
  into used_turns, used_tokens, active_turns
  from public.agent_usage_events
  where user_id = p_user_id;
  return policy || jsonb_build_object(
    'runs_used_today', used_runs,
    'active_runs', active_runs,
    'connector_actions_used_today', used_connector_actions,
    'chat_turns_used_today', used_turns,
    'chat_tokens_used_today', used_tokens,
    'active_chat_turns', active_turns
  );
end;
$$;

create or replace function public.reserve_agent_usage(
  p_user_id uuid,
  p_project_id uuid,
  p_dataset_version_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  policy jsonb;
  daily_count integer;
  token_count bigint;
  active_count integer;
  reservation_id uuid;
  token_reservation integer;
  unlimited boolean;
begin
  if not exists (
    select 1 from public.projects
    join public.workspace_members
      on workspace_members.workspace_id = projects.workspace_id
    where projects.id = p_project_id
      and projects.archived_at is null
      and workspace_members.user_id = p_user_id
  ) then
    raise exception 'Project is not available' using errcode = '42501';
  end if;
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('agent:' || p_user_id::text, 0)
  );
  select private.account_execution_policy(p_user_id) into policy;
  unlimited := coalesce((policy ->> 'unlimited')::boolean, false);
  update public.agent_usage_events
  set status = 'cancelled', completed_at = now()
  where user_id = p_user_id
    and status = 'reserved'
    and created_at < now() - make_interval(
      secs => (policy ->> 'max_chat_seconds')::integer + 60
    );
  select count(*), coalesce(sum(
    case when status = 'reserved' then reserved_tokens
      else input_tokens + output_tokens end
  ), 0)
  into daily_count, token_count
  from public.agent_usage_events
  where user_id = p_user_id
    and created_at >= date_trunc('day', now());
  select count(*) into active_count
  from public.agent_usage_events
  where user_id = p_user_id and status = 'reserved';
  if not unlimited and (
    daily_count >= (policy ->> 'daily_chat_turns')::integer
    or token_count >= (policy ->> 'daily_chat_tokens')::bigint
  ) then
    raise exception 'Daily agent usage limit reached' using errcode = 'P0001';
  end if;
  if active_count >= (policy ->> 'concurrent_chat_turns')::integer then
    raise exception 'Concurrent agent usage limit reached' using errcode = 'P0001';
  end if;
  token_reservation := case
    when unlimited then (policy ->> 'max_chat_tokens')::integer
    else least(
      (policy ->> 'max_chat_tokens')::integer,
      greatest(
        0,
        (policy ->> 'daily_chat_tokens')::bigint - token_count
      )::integer
    )
  end;
  if token_reservation <= 0 then
    raise exception 'Daily agent usage limit reached' using errcode = 'P0001';
  end if;
  insert into public.agent_usage_events (
    user_id, project_id, dataset_version_id, reserved_tokens
  ) values (
    p_user_id, p_project_id, p_dataset_version_id, token_reservation
  ) returning id into reservation_id;
  return jsonb_build_object(
    'id', reservation_id,
    'max_seconds', (policy ->> 'max_chat_seconds')::integer,
    'remaining_tokens', token_reservation
  );
end;
$$;

create or replace function public.apply_billing_event(
  p_event_id text,
  p_event_type text,
  p_livemode boolean,
  p_user_id uuid,
  p_workspace_id uuid,
  p_plan text,
  p_subscription_status text,
  p_customer_id text,
  p_subscription_id text,
  p_price_id text,
  p_current_period_end timestamptz,
  p_cancel_at_period_end boolean
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_plan not in ('free', 'pro')
    or p_subscription_status not in (
      'inactive', 'incomplete', 'incomplete_expired', 'trialing', 'active',
      'past_due', 'canceled', 'unpaid', 'paused'
    ) then
    raise exception 'Invalid billing entitlement' using errcode = '22023';
  end if;
  if not exists (select 1 from auth.users where users.id = p_user_id) then
    raise exception 'User does not exist' using errcode = '23503';
  end if;

  insert into public.billing_webhook_events (event_id, event_type, livemode)
  values (p_event_id, p_event_type, p_livemode)
  on conflict (event_id) do nothing;
  if not found then
    return false;
  end if;

  insert into public.account_entitlements (
    user_id, plan, subscription_status, stripe_customer_id,
    stripe_subscription_id, stripe_price_id, current_period_end,
    cancel_at_period_end
  ) values (
    p_user_id, p_plan, p_subscription_status, p_customer_id,
    p_subscription_id, p_price_id, p_current_period_end,
    coalesce(p_cancel_at_period_end, false)
  )
  on conflict (user_id) do update set
    plan = case
      when public.account_entitlements.plan = 'admin' then 'admin'
      else excluded.plan
    end,
    subscription_status = case
      when public.account_entitlements.plan = 'admin' then 'active'
      else excluded.subscription_status
    end,
    stripe_customer_id = coalesce(
      excluded.stripe_customer_id,
      public.account_entitlements.stripe_customer_id
    ),
    stripe_subscription_id = excluded.stripe_subscription_id,
    stripe_price_id = excluded.stripe_price_id,
    current_period_end = excluded.current_period_end,
    cancel_at_period_end = excluded.cancel_at_period_end;

  if p_workspace_id is not null and exists (
    select 1 from public.workspaces
    where workspaces.id = p_workspace_id
      and workspaces.billing_owner_id = p_user_id
  ) then
    insert into public.workspace_budgets (workspace_id, stripe_customer_id)
    values (p_workspace_id, p_customer_id)
    on conflict (workspace_id) do update set
      stripe_customer_id = coalesce(
        excluded.stripe_customer_id,
        public.workspace_budgets.stripe_customer_id
      );
  end if;
  return true;
end;
$$;

revoke all on function public.apply_billing_event(
  text, text, boolean, uuid, uuid, text, text, text, text, text,
  timestamptz, boolean
) from public, anon, authenticated;
grant execute on function public.apply_billing_event(
  text, text, boolean, uuid, uuid, text, text, text, text, text,
  timestamptz, boolean
) to service_role;

create or replace function private.enforce_run_budget()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  target_workspace_id uuid;
  budget_limit numeric;
  hard boolean;
  used numeric;
  actor_plan text;
begin
  select workspace_id into target_workspace_id
  from public.projects where id = new.project_id;
  select plan into actor_plan
  from private.account_resource_limits(new.actor_id);
  new.cost_estimate_usd := case new.command_type
    when 'training.start' then 2.00
    when 'analysis.python' then 0.25
    when 'prediction.batch' then 0.50
    when 'connector.import' then 0.25
    else 0.05 end;
  if actor_plan = 'admin' then
    return new;
  end if;
  select monthly_limit_usd, hard_limit into budget_limit, hard
  from public.workspace_budgets where workspace_id = target_workspace_id;
  if budget_limit is null then
    insert into public.workspace_budgets (workspace_id)
    values (target_workspace_id) on conflict do nothing;
    budget_limit := 25;
    hard := true;
  end if;
  select coalesce(sum(cost_usd), 0) into used
  from public.usage_ledger
  where workspace_id = target_workspace_id
    and occurred_at >= date_trunc('month', now());
  if hard and used + new.cost_estimate_usd > budget_limit then
    raise exception 'Workspace usage budget exceeded' using errcode = 'P0001';
  end if;
  return new;
end;
$$;

-- Compute prices are versioned so every charge remains reproducible after the
-- published provider rates change. Rates below are the Jul 22, 2026 Modal
-- rates; the 5% service margin is applied when a run is metered.
create table public.compute_resource_prices (
  resource_type text not null check (resource_type in ('cpu', 'memory', 'gpu')),
  resource_name text not null,
  usd_per_unit_second numeric(18, 12) not null check (usd_per_unit_second >= 0),
  effective_at timestamptz not null,
  source_url text not null,
  created_at timestamptz not null default now(),
  primary key (resource_type, resource_name, effective_at)
);

insert into public.compute_resource_prices (
  resource_type, resource_name, usd_per_unit_second, effective_at, source_url
) values
  ('cpu', 'physical-core', 0.000013100000, '2026-07-22T00:00:00Z', 'https://modal.com/pricing'),
  ('memory', 'gib', 0.000002220000, '2026-07-22T00:00:00Z', 'https://modal.com/pricing'),
  ('gpu', 'T4', 0.000164000000, '2026-07-22T00:00:00Z', 'https://modal.com/pricing'),
  ('gpu', 'L4', 0.000222000000, '2026-07-22T00:00:00Z', 'https://modal.com/pricing'),
  ('gpu', 'A10', 0.000306000000, '2026-07-22T00:00:00Z', 'https://modal.com/pricing'),
  ('gpu', 'L40S', 0.000542000000, '2026-07-22T00:00:00Z', 'https://modal.com/pricing'),
  ('gpu', 'A100-40GB', 0.000583000000, '2026-07-22T00:00:00Z', 'https://modal.com/pricing'),
  ('gpu', 'A100-80GB', 0.000694000000, '2026-07-22T00:00:00Z', 'https://modal.com/pricing'),
  ('gpu', 'RTX-PRO-6000', 0.000842000000, '2026-07-22T00:00:00Z', 'https://modal.com/pricing'),
  ('gpu', 'H100', 0.001097000000, '2026-07-22T00:00:00Z', 'https://modal.com/pricing'),
  ('gpu', 'H200', 0.001261000000, '2026-07-22T00:00:00Z', 'https://modal.com/pricing'),
  ('gpu', 'B200', 0.001736000000, '2026-07-22T00:00:00Z', 'https://modal.com/pricing'),
  ('gpu', 'B300', 0.001972000000, '2026-07-22T00:00:00Z', 'https://modal.com/pricing');

create table public.run_compute_usage (
  run_id uuid primary key references public.runs(id) on delete cascade,
  workspace_id uuid not null references public.workspaces(id),
  project_id uuid not null references public.projects(id),
  actor_id uuid references auth.users(id) on delete set null,
  runtime_ms bigint not null check (runtime_ms >= 0),
  cpu_cores numeric(8, 3) not null check (cpu_cores > 0),
  memory_gib numeric(10, 3) not null check (memory_gib > 0),
  gpu text not null,
  gpu_count integer not null check (gpu_count >= 0 and gpu_count <= 8),
  provider_cost_usd numeric(18, 9) not null check (provider_cost_usd >= 0),
  margin_rate numeric(6, 5) not null default 0.05 check (margin_rate >= 0),
  retail_cost_usd numeric(18, 9) not null check (retail_cost_usd >= 0),
  billed_cost_usd numeric(18, 9) not null check (billed_cost_usd >= 0),
  price_snapshot jsonb not null check (jsonb_typeof(price_snapshot) = 'object'),
  created_at timestamptz not null default now()
);

create table public.billing_usage_outbox (
  run_id uuid primary key references public.run_compute_usage(run_id) on delete cascade,
  stripe_customer_id text not null,
  amount_microusd bigint not null check (amount_microusd > 0),
  attempts integer not null default 0 check (attempts >= 0),
  last_error text,
  reported_at timestamptz,
  created_at timestamptz not null default now()
);

alter table public.compute_resource_prices enable row level security;
alter table public.run_compute_usage enable row level security;
alter table public.billing_usage_outbox enable row level security;

create policy "Published compute rates are readable"
on public.compute_resource_prices for select
using (true);
create policy "Project members can read compute usage"
on public.run_compute_usage for select to authenticated
using ((select private.project_role(project_id)) is not null);

grant select on public.compute_resource_prices to anon, authenticated;
grant select on public.run_compute_usage to authenticated;
grant all on public.compute_resource_prices, public.run_compute_usage,
  public.billing_usage_outbox to service_role;

create or replace function public.record_run_compute_usage(
  p_run_id uuid,
  p_runtime_ms bigint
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
  provider_cost numeric;
  retail_cost numeric;
  billed_cost numeric;
  entitlement record;
  existing public.run_compute_usage%rowtype;
begin
  if p_runtime_ms < 0 then
    raise exception 'Runtime cannot be negative' using errcode = '22023';
  end if;
  select * into target from public.runs where id = p_run_id for update;
  if target.id is null or target.status <> 'running' then
    raise exception 'Run is not executing' using errcode = '22023';
  end if;
  if target.command_type not in (
    'analysis.python', 'training.start', 'prediction.batch', 'connector.import'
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
  cpu_value := (target.compute_profile ->> 'cpu')::numeric;
  memory_value := (target.compute_profile ->> 'memory_mb')::numeric / 1024;
  gpu_value := coalesce(target.compute_profile ->> 'gpu', 'none');
  gpu_count_value := case when gpu_value = 'none' then 0 else
    coalesce((target.compute_profile ->> 'gpu_count')::integer, 1) end;
  seconds_value := least(
    p_runtime_ms,
    (target.compute_profile ->> 'timeout_seconds')::bigint * 1000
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
    billed_cost_usd,
    price_snapshot
  ) values (
    target.id, target_workspace_id, target.project_id, target.actor_id,
    p_runtime_ms, cpu_value, memory_value, gpu_value, gpu_count_value,
    provider_cost,
    retail_cost, billed_cost,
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
    'cost_usd', billed_cost,
    'meter_pending', billed_cost > 0
  );
end;
$$;

revoke all on function public.record_run_compute_usage(uuid, bigint)
  from public, anon, authenticated;
grant execute on function public.record_run_compute_usage(uuid, bigint)
  to service_role;
