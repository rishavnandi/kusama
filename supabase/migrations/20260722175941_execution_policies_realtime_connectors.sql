-- Per-account execution guardrails, externally cancellable compute, secure
-- lifecycle broadcasts, and managed connector identities.

alter table public.runs
  add column compute_profile jsonb not null default '{}'::jsonb
    check (jsonb_typeof(compute_profile) = 'object'),
  add column external_execution_id text,
  add column external_execution_kind text
    check (external_execution_kind in ('function_call', 'sandbox'));

create index runs_actor_created_idx
  on public.runs(actor_id, created_at desc)
  where actor_id is not null;

create table public.agent_usage_events (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  project_id uuid not null references public.projects(id) on delete cascade,
  dataset_version_id uuid references public.dataset_versions(id) on delete set null,
  status text not null default 'reserved'
    check (status in ('reserved', 'succeeded', 'failed', 'cancelled')),
  input_tokens integer not null default 0 check (input_tokens >= 0),
  output_tokens integer not null default 0 check (output_tokens >= 0),
  reserved_tokens integer not null default 0 check (reserved_tokens >= 0),
  runtime_ms bigint check (runtime_ms >= 0),
  created_at timestamptz not null default now(),
  completed_at timestamptz
);

create index agent_usage_events_user_created_idx
  on public.agent_usage_events(user_id, created_at desc);
create index agent_usage_events_active_idx
  on public.agent_usage_events(user_id)
  where status = 'reserved';

alter table public.agent_usage_events enable row level security;
create policy "Users can read their agent usage"
on public.agent_usage_events for select to authenticated
using ((select auth.uid()) = user_id);
grant select on public.agent_usage_events to authenticated;
grant all on public.agent_usage_events to service_role;

alter table public.connections
  drop constraint if exists connections_provider_check;
alter table public.connections
  alter column encrypted_credentials drop not null,
  add column external_account_id text,
  add column toolkit text,
  add column status text not null default 'active'
    check (status in ('pending', 'active', 'failed', 'revoked')),
  add column metadata jsonb not null default '{}'::jsonb
    check (jsonb_typeof(metadata) = 'object'),
  add constraint connections_provider_check
    check (provider in ('postgres', 'composio')),
  add constraint connections_credentials_check check (
    (provider = 'postgres' and encrypted_credentials is not null)
    or (provider = 'composio' and external_account_id is not null)
  );

alter table public.runs drop constraint if exists runs_command_type_check;
alter table public.runs add constraint runs_command_type_check check (command_type in (
  'analysis.sql', 'analysis.python', 'dataset.transform', 'training.start',
  'model.register', 'deployment.promote', 'prediction.batch',
  'connector.import', 'connector.action'
));

create or replace function private.account_execution_policy(p_user_id uuid)
returns jsonb
language sql
stable
security definer
set search_path = ''
as $$
  select case
    when entitlement.plan = 'pro'
      and entitlement.subscription_status in ('active', 'trialing')
    then jsonb_build_object(
      'plan', 'pro', 'daily_runs', 100, 'concurrent_runs', 3,
      'max_runtime_seconds', 3600, 'max_cpu', 16, 'max_memory_mb', 65536,
      'allowed_gpus', jsonb_build_array(
        'none', 'T4', 'L4', 'A10', 'L40S', 'A100-40GB', 'A100-80GB',
        'H100', 'H200', 'B200', 'B300', 'RTX-PRO-6000'
      ),
      'daily_chat_turns', 250, 'daily_chat_tokens', 1000000,
      'concurrent_chat_turns', 3, 'max_chat_seconds', 120,
      'max_chat_tokens', 32000
    )
    else jsonb_build_object(
      'plan', 'free', 'daily_runs', 5, 'concurrent_runs', 1,
      'max_runtime_seconds', 120, 'max_cpu', 1, 'max_memory_mb', 2048,
      'allowed_gpus', jsonb_build_array('none'),
      'daily_chat_turns', 20, 'daily_chat_tokens', 50000,
      'concurrent_chat_turns', 1, 'max_chat_seconds', 45,
      'max_chat_tokens', 8000
    ) end
  from (select 1) fallback
  left join public.account_entitlements entitlement
    on entitlement.user_id = p_user_id;
$$;
revoke all on function private.account_execution_policy(uuid)
  from public, anon, authenticated;

create or replace function public.get_execution_policy(p_user_id uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare policy jsonb; used_runs integer; active_runs integer;
  used_turns integer; used_tokens bigint; active_turns integer;
begin
  select private.account_execution_policy(p_user_id) into policy;
  select count(*) filter (where created_at >= date_trunc('day', now())),
    count(*) filter (where status in ('queued', 'running'))
  into used_runs, active_runs from public.runs
  where actor_id = p_user_id
    and command_type in ('analysis.python', 'training.start', 'prediction.batch',
      'connector.import', 'connector.action');
  select count(*) filter (where created_at >= date_trunc('day', now())),
    coalesce(sum(input_tokens + output_tokens)
      filter (where created_at >= date_trunc('day', now())), 0),
    count(*) filter (where status = 'reserved')
  into used_turns, used_tokens, active_turns
  from public.agent_usage_events where user_id = p_user_id;
  return policy || jsonb_build_object(
    'runs_used_today', used_runs, 'active_runs', active_runs,
    'chat_turns_used_today', used_turns, 'chat_tokens_used_today', used_tokens,
    'active_chat_turns', active_turns
  );
end;
$$;
revoke all on function public.get_execution_policy(uuid)
  from public, anon, authenticated;
grant execute on function public.get_execution_policy(uuid) to service_role;

create or replace function private.enforce_actor_execution_policy()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare policy jsonb; compute jsonb; requested_gpu text; requested_cpu numeric;
  requested_memory integer; requested_timeout integer; daily_count integer;
  active_count integer;
begin
  if new.actor_id is null or new.command_type not in (
    'analysis.python', 'training.start', 'prediction.batch',
    'connector.import', 'connector.action'
  ) then return new; end if;
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('execution:' || new.actor_id::text, 0));
  select private.account_execution_policy(new.actor_id) into policy;
  compute := coalesce(new.command_payload #> '{config,compute}',
    new.command_payload -> 'compute', '{}'::jsonb);
  requested_gpu := coalesce(nullif(compute ->> 'gpu', ''), 'none');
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
    or not ((policy -> 'allowed_gpus') ? requested_gpu) then
    raise exception 'Compute selection exceeds the account plan'
      using errcode = 'P0001';
  end if;
  select count(*) filter (where created_at >= date_trunc('day', now())),
    count(*) filter (where status in ('queued', 'running'))
  into daily_count, active_count from public.runs
  where actor_id = new.actor_id
    and command_type in ('analysis.python', 'training.start', 'prediction.batch',
      'connector.import', 'connector.action');
  if daily_count >= (policy ->> 'daily_runs')::integer then
    raise exception 'Daily compute run limit reached' using errcode = 'P0001';
  end if;
  if active_count >= (policy ->> 'concurrent_runs')::integer then
    raise exception 'Concurrent compute run limit reached' using errcode = 'P0001';
  end if;
  new.compute_profile := jsonb_build_object(
    'cpu', requested_cpu, 'memory_mb', requested_memory,
    'gpu', requested_gpu, 'timeout_seconds', requested_timeout
  );
  return new;
end;
$$;
revoke all on function private.enforce_actor_execution_policy()
  from public, anon, authenticated;
create trigger enforce_actor_execution_policy
before insert on public.runs for each row
execute function private.enforce_actor_execution_policy();

create or replace function public.reserve_agent_usage(
  p_user_id uuid, p_project_id uuid, p_dataset_version_id uuid
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare policy jsonb; daily_count integer; token_count bigint;
  active_count integer; reservation_id uuid; token_reservation integer;
begin
  if not exists (
    select 1 from public.projects
    join public.workspace_members
      on workspace_members.workspace_id = projects.workspace_id
    where projects.id = p_project_id and projects.archived_at is null
      and workspace_members.user_id = p_user_id
  ) then raise exception 'Project is not available' using errcode = '42501'; end if;
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('agent:' || p_user_id::text, 0));
  select private.account_execution_policy(p_user_id) into policy;
  update public.agent_usage_events set status = 'cancelled', completed_at = now()
  where user_id = p_user_id and status = 'reserved'
    and created_at < now() - make_interval(
      secs => (policy ->> 'max_chat_seconds')::integer + 60);
  select count(*), coalesce(sum(
    case when status = 'reserved' then reserved_tokens
      else input_tokens + output_tokens end
  ), 0)
  into daily_count, token_count from public.agent_usage_events
  where user_id = p_user_id and created_at >= date_trunc('day', now());
  select count(*) into active_count from public.agent_usage_events
  where user_id = p_user_id and status = 'reserved';
  if daily_count >= (policy ->> 'daily_chat_turns')::integer
    or token_count >= (policy ->> 'daily_chat_tokens')::bigint then
    raise exception 'Daily agent usage limit reached' using errcode = 'P0001';
  end if;
  if active_count >= (policy ->> 'concurrent_chat_turns')::integer then
    raise exception 'Concurrent agent usage limit reached' using errcode = 'P0001';
  end if;
  token_reservation := least(
    (policy ->> 'max_chat_tokens')::integer,
    greatest(0, (policy ->> 'daily_chat_tokens')::bigint - token_count)::integer
  );
  if token_reservation <= 0 then
    raise exception 'Daily agent usage limit reached' using errcode = 'P0001';
  end if;
  insert into public.agent_usage_events (
    user_id, project_id, dataset_version_id, reserved_tokens
  ) values (p_user_id, p_project_id, p_dataset_version_id, token_reservation)
  returning id into reservation_id;
  return jsonb_build_object(
    'id', reservation_id,
    'max_seconds', (policy ->> 'max_chat_seconds')::integer,
    'remaining_tokens', token_reservation
  );
end;
$$;
revoke all on function public.reserve_agent_usage(uuid, uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.reserve_agent_usage(uuid, uuid, uuid)
  to service_role;

create or replace function public.settle_agent_usage(
  p_id uuid, p_status text, p_input_tokens integer,
  p_output_tokens integer, p_runtime_ms bigint
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_status not in ('succeeded', 'failed', 'cancelled')
    or p_input_tokens < 0 or p_output_tokens < 0 or p_runtime_ms < 0 then
    raise exception 'Invalid agent usage settlement' using errcode = '22023';
  end if;
  update public.agent_usage_events set status = p_status,
    input_tokens = p_input_tokens, output_tokens = p_output_tokens,
    reserved_tokens = 0, runtime_ms = p_runtime_ms, completed_at = now()
  where id = p_id and status = 'reserved';
  return found;
end;
$$;
revoke all on function public.settle_agent_usage(uuid, text, integer, integer, bigint)
  from public, anon, authenticated;
grant execute on function public.settle_agent_usage(uuid, text, integer, integer, bigint)
  to service_role;

create or replace function public.mark_run_external_execution(
  p_run_id uuid, p_execution_id text, p_execution_kind text
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  if p_execution_id is null or length(p_execution_id) not between 1 and 500
    or p_execution_kind not in ('function_call', 'sandbox') then
    raise exception 'Invalid external execution' using errcode = '22023';
  end if;
  update public.runs set external_execution_id = p_execution_id,
    external_execution_kind = p_execution_kind, updated_at = now()
  where id = p_run_id and status = 'running';
  return found;
end;
$$;
revoke all on function public.mark_run_external_execution(uuid, text, text)
  from public, anon, authenticated;
grant execute on function public.mark_run_external_execution(uuid, text, text)
  to service_role;

create or replace function private.broadcast_project_lifecycle()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare target_project_id uuid;
begin
  target_project_id := case tg_table_name
    when 'runs' then new.project_id
    when 'experiments' then new.project_id
    when 'model_versions' then new.project_id
    when 'deployments' then new.project_id
  end;
  if target_project_id is not null then
    perform realtime.send(
      jsonb_build_object(
        'resource', tg_table_name, 'id', new.id, 'status',
        coalesce(to_jsonb(new) ->> 'stage', to_jsonb(new) ->> 'status'),
        'updated_at', now()
      ),
      'lifecycle_changed',
      'project:' || target_project_id::text || ':lifecycle', true
    );
  end if;
  return null;
end;
$$;
revoke all on function private.broadcast_project_lifecycle() from public;

create trigger runs_broadcast_lifecycle
after insert or update on public.runs for each row
execute function private.broadcast_project_lifecycle();
create trigger experiments_broadcast_lifecycle
after insert or update on public.experiments for each row
execute function private.broadcast_project_lifecycle();
create trigger model_versions_broadcast_lifecycle
after insert or update on public.model_versions for each row
execute function private.broadcast_project_lifecycle();
create trigger deployments_broadcast_lifecycle
after insert or update on public.deployments for each row
execute function private.broadcast_project_lifecycle();

create policy "Project members can receive lifecycle broadcasts"
on realtime.messages for select to authenticated
using (
  extension = 'broadcast'
  and case
    when (select realtime.topic())
      ~ '^project:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}:lifecycle$'
    then (select private.project_role(
      split_part((select realtime.topic()), ':', 2)::uuid
    )) is not null
    else false
  end
);

-- Extend the product submission boundary with approval-gated connector actions.
create or replace function public.submit_product_run(
  p_user_id uuid, p_project_id uuid, p_command_type text,
  p_payload jsonb, p_idempotency_key text
) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare member_role text; existing public.runs%rowtype; created public.runs%rowtype;
  version_project uuid; approval_required boolean; task_name text;
begin
  if p_command_type not in (
    'analysis.python', 'training.start', 'model.register',
    'deployment.promote', 'prediction.batch', 'connector.import',
    'connector.action'
  ) or jsonb_typeof(p_payload) is distinct from 'object'
    or length(p_idempotency_key) not between 16 and 128 then
    raise exception 'Invalid product command' using errcode = '22023';
  end if;
  if (
    p_command_type = 'analysis.python'
    and not exists (select 1 from public.feature_flags where key = 'python_analysis' and enabled)
  ) or (
    p_command_type = 'training.start'
    and not exists (select 1 from public.feature_flags where key = 'training' and enabled)
  ) or (
    p_command_type in ('connector.import', 'connector.action')
    and not exists (select 1 from public.feature_flags where key = 'connectors' and enabled)
  ) then raise exception 'Product feature is disabled' using errcode = '22023'; end if;
  select workspace_members.role into member_role from public.projects
  join public.workspace_members on workspace_members.workspace_id = projects.workspace_id
  where projects.id = p_project_id and projects.archived_at is null
    and workspace_members.user_id = p_user_id;
  if member_role is null or member_role not in ('owner', 'editor') then
    raise exception 'Workspace write access is required' using errcode = '42501';
  end if;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(
    p_project_id::text || ':' || p_user_id::text || ':' || p_idempotency_key, 0));
  select * into existing from public.runs where project_id = p_project_id
    and actor_id = p_user_id and idempotency_key = p_idempotency_key;
  if existing.id is not null then
    if existing.command_type is distinct from p_command_type
      or existing.command_payload is distinct from p_payload then
      raise exception 'Idempotency key does not match the original command' using errcode = '22023';
    end if;
    return to_jsonb(existing) || jsonb_build_object('created', false);
  end if;
  if p_payload ? 'dataset_version_id' then
    select datasets.project_id into version_project from public.dataset_versions
    join public.datasets on datasets.id = dataset_versions.dataset_id
    where dataset_versions.id = (p_payload ->> 'dataset_version_id')::uuid
      and dataset_versions.status = 'ready';
    if version_project is distinct from p_project_id then
      raise exception 'Dataset version is not available' using errcode = '22023';
    end if;
  end if;
  if p_command_type in ('connector.import', 'connector.action') and not exists (
    select 1 from public.connections where connections.id = (p_payload ->> 'connection_id')::uuid
      and connections.project_id = p_project_id and connections.status = 'active'
      and case
        when p_command_type = 'connector.action' then
          connections.provider = 'composio' and connections.toolkit = 'gmail'
        when connections.provider = 'composio' then connections.toolkit = 'googledrive'
        else connections.provider = 'postgres'
      end
  ) then raise exception 'Connection is not available for this action' using errcode = '22023'; end if;
  approval_required := p_command_type in (
    'analysis.python', 'training.start', 'model.register', 'deployment.promote',
    'prediction.batch', 'connector.import', 'connector.action'
  );
  insert into public.runs (
    project_id, actor_id, command_type, command_payload, idempotency_key, status
  ) values (
    p_project_id, p_user_id, p_command_type, p_payload, p_idempotency_key,
    case when approval_required and coalesce((p_payload ->> 'approved')::boolean, false) is not true
      then 'waiting_approval' else 'queued' end
  ) returning * into created;
  if approval_required then
    insert into public.run_approvals (
      run_id, scope, reason, estimated_cost_usd, status, decided_by, decided_at
    ) values (
      created.id, p_command_type, 'User submitted a compute or external action command', 0,
      case when (p_payload ->> 'approved')::boolean then 'approved' else 'pending' end,
      case when (p_payload ->> 'approved')::boolean then p_user_id end,
      case when (p_payload ->> 'approved')::boolean then now() end
    );
  end if;
  if p_command_type = 'training.start' then
    task_name := coalesce(nullif(p_payload #>> '{config,task}', ''), 'auto');
    if task_name = 'auto' then task_name := 'binary_classification'; end if;
    insert into public.training_run_requests (run_id, config) values (created.id, p_payload -> 'config');
    insert into public.experiments (
      project_id, dataset_version_id, run_id, name, task, target_column,
      config, primary_metric, created_by
    ) values (
      p_project_id, (p_payload ->> 'dataset_version_id')::uuid, created.id,
      p_payload ->> 'name', task_name, p_payload #>> '{config,target}',
      p_payload -> 'config', coalesce(p_payload #>> '{config,primary_metric}', 'accuracy'), p_user_id
    );
  elsif p_command_type = 'analysis.python' then
    insert into public.analyses (project_id, dataset_version_id, run_id, name, sql, created_by)
    values (p_project_id, (p_payload ->> 'dataset_version_id')::uuid, created.id,
      p_payload ->> 'name', '-- Python analysis --' || chr(10) || (p_payload ->> 'code'), p_user_id);
  elsif p_command_type = 'prediction.batch' then
    insert into public.batch_predictions (run_id, deployment_id, input_version_id)
    values (created.id, (p_payload ->> 'deployment_id')::uuid, (p_payload ->> 'dataset_version_id')::uuid);
  end if;
  return to_jsonb(created) || jsonb_build_object('created', true);
end;
$$;
revoke all on function public.submit_product_run(uuid, uuid, text, jsonb, text)
  from public, anon, authenticated;
grant execute on function public.submit_product_run(uuid, uuid, text, jsonb, text)
  to service_role;

-- Keep connector actions in the same budget and usage category as imports.
create or replace function private.enforce_run_budget()
returns trigger language plpgsql security definer set search_path = '' as $$
declare target_workspace_id uuid; budget_limit numeric; hard boolean; used numeric;
begin
  select projects.workspace_id into target_workspace_id from public.projects where id = new.project_id;
  new.cost_estimate_usd := case new.command_type
    when 'training.start' then 2.00
    when 'analysis.python' then 0.25
    when 'prediction.batch' then 0.50
    when 'connector.import' then 0.25
    when 'connector.action' then 0.25
    else 0.05 end;
  select monthly_limit_usd, hard_limit into budget_limit, hard
  from public.workspace_budgets where workspace_budgets.workspace_id = target_workspace_id;
  if budget_limit is null then
    insert into public.workspace_budgets (workspace_id) values (target_workspace_id)
    on conflict do nothing;
    budget_limit := 25; hard := true;
  end if;
  select coalesce(sum(cost_usd), 0) into used from public.usage_ledger
  where usage_ledger.workspace_id = target_workspace_id
    and occurred_at >= date_trunc('month', now());
  if hard and used + new.cost_estimate_usd > budget_limit then
    raise exception 'Workspace usage budget exceeded' using errcode = 'P0001';
  end if;
  return new;
end;
$$;
revoke all on function private.enforce_run_budget() from public, anon, authenticated;

create or replace function private.record_terminal_run()
returns trigger language plpgsql security definer set search_path = '' as $$
declare target_workspace_id uuid; run_category text;
begin
  if old.status = new.status or new.status not in ('succeeded', 'failed', 'cancelled') then
    return new;
  end if;
  select workspace_id into target_workspace_id from public.projects where id = new.project_id;
  if new.status = 'succeeded' then
    insert into public.provenance_manifests (project_id, run_id, manifest, checksum_sha256)
    values (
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
    run_category := case
      when new.command_type = 'training.start' then 'training'
      when new.command_type in ('deployment.promote', 'model.register') then 'inference'
      when new.command_type = 'prediction.batch' then 'inference'
      when new.command_type in ('connector.import', 'connector.action') then 'connector'
      else 'analysis' end;
    insert into public.usage_ledger (
      workspace_id, project_id, run_id, category, quantity, unit, cost_usd
    ) values (
      target_workspace_id, new.project_id, new.id, run_category, 1, 'run',
      coalesce(new.input_cost_usd, 0) + coalesce(new.output_cost_usd, 0)
    ) on conflict (run_id, category, unit) do nothing;
  end if;
  insert into public.notification_outbox (workspace_id, user_id, event_key, template, payload)
  select target_workspace_id, members.user_id, new.id::text || ':' || new.status,
    'run_' || new.status,
    jsonb_build_object('run_id', new.id, 'project_id', new.project_id, 'command_type', new.command_type)
  from public.workspace_members members
  left join public.notification_preferences preferences
    on preferences.workspace_id = members.workspace_id and preferences.user_id = members.user_id
  where members.workspace_id = target_workspace_id
    and case when new.status = 'succeeded' then coalesce(preferences.run_succeeded, true)
      else coalesce(preferences.run_failed, true) end
  on conflict (workspace_id, user_id, event_key) do nothing;
  return new;
end;
$$;
revoke all on function private.record_terminal_run() from public, anon, authenticated;

-- Atomically complete derived dataset runs and attach queryable profile metadata.
create or replace function public.complete_product_run_v2(
  p_run_id uuid, p_result jsonb
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare completed boolean; target_type text; profile jsonb; result_preview jsonb;
begin
  select command_type into target_type from public.runs where id = p_run_id;
  completed := public.complete_product_run(p_run_id, p_result);
  if not completed or target_type not in ('connector.import', 'prediction.batch') then
    return completed;
  end if;
  profile := p_result -> 'profile';
  result_preview := p_result -> 'preview';
  if jsonb_typeof(profile) is distinct from 'object'
    or jsonb_typeof(profile -> 'columns') is distinct from 'array'
    or jsonb_typeof(result_preview) is distinct from 'array'
    or jsonb_array_length(result_preview) > 50
    or (profile ->> 'column_count')::integer <> jsonb_array_length(profile -> 'columns')
    or (profile ->> 'row_count')::bigint < 0
    or (profile ->> 'size_bytes')::bigint < 0
    or profile ->> 'health_status' is null
    or profile ->> 'health_status' not in ('healthy', 'warning')
    or profile ->> 'distribution_status' is null
    or profile ->> 'distribution_status' not in ('complete', 'partial') then
    raise exception 'Invalid derived dataset result' using errcode = '22023';
  end if;
  delete from public.dataset_columns where dataset_version_id = p_run_id;
  insert into public.dataset_columns (
    dataset_version_id, position, name, data_type, null_percentage,
    unique_count, sample, minimum, maximum, mean, standard_deviation,
    outlier_percentage
  )
  select p_run_id, column_value.ordinality::integer - 1,
    column_value.item ->> 'name', column_value.item ->> 'type',
    (column_value.item ->> 'null_percentage')::numeric,
    (column_value.item ->> 'unique_count')::bigint,
    column_value.item -> 'sample',
    (column_value.item ->> 'minimum')::double precision,
    (column_value.item ->> 'maximum')::double precision,
    (column_value.item ->> 'mean')::double precision,
    (column_value.item ->> 'standard_deviation')::double precision,
    (column_value.item ->> 'outlier_percentage')::numeric
  from jsonb_array_elements(profile -> 'columns')
    with ordinality as column_value(item, ordinality);
  update public.dataset_versions set
    row_count = (profile ->> 'row_count')::bigint,
    column_count = (profile ->> 'column_count')::integer,
    size_bytes = (profile ->> 'size_bytes')::bigint,
    completeness = (profile ->> 'completeness')::numeric,
    duplicate_percentage = (profile ->> 'duplicate_percentage')::numeric,
    preview = result_preview,
    health_status = profile ->> 'health_status',
    distribution_path = profile ->> 'distribution_path',
    distribution_status = profile ->> 'distribution_status'
  where id = p_run_id;
  return true;
end;
$$;
revoke all on function public.complete_product_run_v2(uuid, jsonb)
  from public, anon, authenticated;
grant execute on function public.complete_product_run_v2(uuid, jsonb)
  to service_role;
