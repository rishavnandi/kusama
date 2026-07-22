-- Product completion layer. Durable execution remains rooted in public.runs;
-- every resource below is either an immutable input/output or an auditable view
-- of a run. Privileged writes are service-only and user reads remain RLS scoped.

alter table public.runs drop constraint if exists runs_command_type_check;
alter table public.runs add constraint runs_command_type_check check (command_type in (
  'analysis.sql', 'analysis.python', 'dataset.transform', 'training.start',
  'model.register', 'deployment.promote', 'prediction.batch', 'connector.import'
));
alter table public.runs drop constraint if exists runs_status_check;
alter table public.runs add constraint runs_status_check check (status in (
  'queued', 'waiting_approval', 'running', 'succeeded', 'failed', 'cancelled'
));
alter table public.runs
  add column if not exists parent_run_id uuid references public.runs(id),
  add column if not exists cancellation_requested_at timestamptz,
  add column if not exists cost_estimate_usd numeric(12, 6) check (cost_estimate_usd >= 0);

create table public.run_approvals (
  id uuid primary key default gen_random_uuid(),
  run_id uuid not null unique references public.runs(id) on delete cascade,
  scope text not null check (length(scope) between 1 and 100),
  reason text not null check (length(reason) between 3 and 500),
  estimated_cost_usd numeric(12, 6) not null default 0 check (estimated_cost_usd >= 0),
  status text not null default 'pending' check (status in ('pending', 'approved', 'rejected', 'expired')),
  decided_by uuid references auth.users(id) on delete set null,
  decided_at timestamptz,
  created_at timestamptz not null default now()
);

create table public.analysis_plans (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id),
  dataset_version_id uuid not null references public.dataset_versions(id),
  conversation_id uuid references public.agent_threads(id) on delete set null,
  name text not null check (length(name) between 1 and 100),
  objective text not null check (length(objective) between 1 and 2000),
  steps jsonb not null check (jsonb_typeof(steps) = 'array' and jsonb_array_length(steps) between 1 and 30),
  expected_outputs jsonb not null default '[]'::jsonb check (jsonb_typeof(expected_outputs) = 'array'),
  risk_level text not null default 'low' check (risk_level in ('low', 'medium', 'high')),
  estimated_cost_usd numeric(12, 6) not null default 0 check (estimated_cost_usd >= 0),
  revision integer not null default 1 check (revision > 0),
  supersedes_id uuid references public.analysis_plans(id),
  created_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now()
);

create table public.artifacts (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id),
  run_id uuid not null references public.runs(id),
  kind text not null check (kind in (
    'analysis_result', 'plot', 'report', 'code', 'model', 'metrics', 'logs',
    'provenance', 'prediction_output', 'drift_report'
  )),
  storage_path text not null unique,
  checksum_sha256 text not null check (checksum_sha256 ~ '^[0-9a-f]{64}$'),
  media_type text not null,
  size_bytes bigint not null check (size_bytes >= 0),
  metadata jsonb not null default '{}'::jsonb check (jsonb_typeof(metadata) = 'object'),
  created_at timestamptz not null default now()
);

create table public.provenance_manifests (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id),
  run_id uuid not null unique references public.runs(id),
  manifest jsonb not null check (
    jsonb_typeof(manifest) = 'object'
    and manifest ? 'command' and manifest ? 'environment'
    and manifest ? 'inputs' and manifest ? 'outputs'
  ),
  checksum_sha256 text not null check (checksum_sha256 ~ '^[0-9a-f]{64}$'),
  created_at timestamptz not null default now()
);

create table public.analysis_outputs (
  id uuid primary key default gen_random_uuid(),
  analysis_id uuid references public.analyses(id) on delete cascade,
  run_id uuid not null references public.runs(id),
  position integer not null check (position >= 0),
  output_type text not null check (output_type in ('markdown', 'table', 'plotly', 'code', 'file')),
  payload jsonb not null,
  artifact_id uuid references public.artifacts(id),
  created_at timestamptz not null default now(),
  unique (run_id, position)
);

create table public.experiments (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id),
  dataset_version_id uuid not null references public.dataset_versions(id),
  run_id uuid not null unique references public.runs(id),
  name text not null check (length(name) between 1 and 100),
  task text not null check (task in ('binary_classification', 'multiclass_classification', 'regression')),
  target_column text not null,
  config jsonb not null check (jsonb_typeof(config) = 'object'),
  primary_metric text not null,
  status text not null default 'queued' check (status in ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
  created_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  completed_at timestamptz
);

create table public.experiment_candidates (
  id uuid primary key default gen_random_uuid(),
  experiment_id uuid not null references public.experiments(id) on delete cascade,
  rank integer not null check (rank > 0),
  algorithm text not null,
  metrics jsonb not null check (jsonb_typeof(metrics) = 'object'),
  model_artifact_id uuid references public.artifacts(id),
  runtime_ms bigint check (runtime_ms >= 0),
  created_at timestamptz not null default now(),
  unique (experiment_id, rank)
);

create table public.model_versions (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id),
  experiment_id uuid not null references public.experiments(id),
  candidate_id uuid not null references public.experiment_candidates(id),
  name text not null check (length(name) between 1 and 100),
  version integer not null check (version > 0),
  task text not null check (task in ('binary_classification', 'multiclass_classification', 'regression')),
  input_schema jsonb not null check (jsonb_typeof(input_schema) = 'object'),
  output_schema jsonb not null check (jsonb_typeof(output_schema) = 'object'),
  model_artifact_id uuid not null references public.artifacts(id),
  checksum_sha256 text not null check (checksum_sha256 ~ '^[0-9a-f]{64}$'),
  created_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  unique (project_id, name, version), unique (candidate_id)
);

create table public.deployments (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id),
  name text not null check (length(name) between 1 and 100),
  active_model_version_id uuid references public.model_versions(id),
  status text not null default 'inactive' check (status in ('inactive', 'active', 'degraded')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (project_id, name)
);

create table public.deployment_history (
  id bigint generated always as identity primary key,
  deployment_id uuid not null references public.deployments(id) on delete cascade,
  model_version_id uuid not null references public.model_versions(id),
  action text not null check (action in ('promoted', 'rolled_back')),
  run_id uuid not null references public.runs(id),
  actor_id uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now()
);

create table public.prediction_api_keys (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id),
  deployment_id uuid not null references public.deployments(id) on delete cascade,
  name text not null,
  key_prefix text not null,
  key_hash text not null unique,
  rate_limit_per_minute integer not null default 60 check (rate_limit_per_minute between 1 and 10000),
  expires_at timestamptz,
  revoked_at timestamptz,
  created_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now()
);

create table public.prediction_events (
  id bigint generated always as identity primary key,
  project_id uuid not null references public.projects(id),
  deployment_id uuid not null references public.deployments(id),
  model_version_id uuid not null references public.model_versions(id),
  status text not null check (status in ('succeeded', 'failed')),
  latency_ms integer check (latency_ms >= 0),
  schema_valid boolean not null,
  aggregate jsonb not null default '{}'::jsonb,
  occurred_at timestamptz not null default now()
);

create table public.batch_predictions (
  run_id uuid primary key references public.runs(id),
  deployment_id uuid not null references public.deployments(id),
  input_version_id uuid not null references public.dataset_versions(id),
  output_version_id uuid references public.dataset_versions(id),
  artifact_id uuid references public.artifacts(id)
);

create table public.connections (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id),
  provider text not null check (provider in ('postgres')),
  name text not null check (length(name) between 1 and 100),
  encrypted_credentials text not null,
  created_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  unique (project_id, name)
);

create table public.workspace_invitations (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces(id),
  email text not null,
  role text not null check (role in ('owner', 'editor', 'viewer')),
  token_hash text not null unique,
  invited_by uuid references auth.users(id) on delete set null,
  expires_at timestamptz not null,
  accepted_at timestamptz,
  created_at timestamptz not null default now()
);

create table public.notification_preferences (
  workspace_id uuid not null references public.workspaces(id),
  user_id uuid not null references auth.users(id) on delete cascade,
  run_succeeded boolean not null default true,
  run_failed boolean not null default true,
  budget_warning boolean not null default true,
  primary key (workspace_id, user_id)
);

create table public.notification_outbox (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces(id),
  user_id uuid references auth.users(id) on delete cascade,
  event_key text not null,
  template text not null,
  payload jsonb not null default '{}'::jsonb,
  sent_at timestamptz,
  created_at timestamptz not null default now(),
  unique (workspace_id, user_id, event_key)
);

create table public.workspace_budgets (
  workspace_id uuid primary key references public.workspaces(id),
  monthly_limit_usd numeric(12, 2) not null default 25 check (monthly_limit_usd >= 0),
  hard_limit boolean not null default true,
  stripe_customer_id text unique,
  updated_at timestamptz not null default now()
);

create table public.usage_ledger (
  id bigint generated always as identity primary key,
  workspace_id uuid not null references public.workspaces(id),
  project_id uuid references public.projects(id),
  run_id uuid references public.runs(id),
  category text not null check (category in ('storage', 'analysis', 'training', 'inference', 'connector')),
  quantity numeric(18, 6) not null check (quantity >= 0),
  unit text not null,
  cost_usd numeric(12, 6) not null check (cost_usd >= 0),
  occurred_at timestamptz not null default now(),
  unique (run_id, category, unit)
);

create table public.feature_flags (
  key text primary key,
  enabled boolean not null default false,
  description text not null default '',
  updated_at timestamptz not null default now()
);

insert into public.feature_flags (key, enabled, description) values
  ('python_analysis', true, 'Generated Python in an isolated Modal Sandbox'),
  ('training', true, 'Durable AutoML experiments'),
  ('online_inference', true, 'Shared online inference application'),
  ('connectors', true, 'Postgres connector ingestion')
on conflict (key) do nothing;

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
drop trigger if exists enforce_run_budget on public.runs;
create trigger enforce_run_budget before insert on public.runs
for each row execute function private.enforce_run_budget();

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
      when new.command_type = 'connector.import' then 'connector'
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
drop trigger if exists record_terminal_run on public.runs;
create trigger record_terminal_run after update of status on public.runs
for each row execute function private.record_terminal_run();

create index artifacts_run_idx on public.artifacts(run_id);
create index analysis_plans_project_idx on public.analysis_plans(project_id, created_at desc);
create index experiments_project_idx on public.experiments(project_id, created_at desc);
create index model_versions_project_idx on public.model_versions(project_id, created_at desc);
create index deployments_project_idx on public.deployments(project_id);
create index prediction_events_deployment_idx on public.prediction_events(deployment_id, occurred_at desc);
create index usage_ledger_workspace_idx on public.usage_ledger(workspace_id, occurred_at desc);

-- Project-scoped resources all share the same membership boundary.
do $$
declare table_name text;
begin
  foreach table_name in array array[
    'analysis_plans', 'artifacts', 'provenance_manifests', 'experiments',
    'model_versions', 'deployments', 'prediction_api_keys', 'prediction_events',
    'connections'
  ] loop
    execute format('alter table public.%I enable row level security', table_name);
    execute format(
      'create policy "Members can read %1$s" on public.%1$I for select to authenticated using ((select private.project_role(project_id)) is not null)',
      table_name
    );
  end loop;
end $$;

alter table public.run_approvals enable row level security;
alter table public.analysis_outputs enable row level security;
alter table public.experiment_candidates enable row level security;
alter table public.deployment_history enable row level security;
alter table public.batch_predictions enable row level security;
alter table public.workspace_invitations enable row level security;
alter table public.notification_preferences enable row level security;
alter table public.notification_outbox enable row level security;
alter table public.workspace_budgets enable row level security;
alter table public.usage_ledger enable row level security;

create policy "Members can read run approvals" on public.run_approvals for select to authenticated
using (exists (select 1 from public.runs where runs.id = run_id and (select private.project_role(runs.project_id)) is not null));
create policy "Members can read analysis outputs" on public.analysis_outputs for select to authenticated
using (exists (select 1 from public.runs where runs.id = run_id and (select private.project_role(runs.project_id)) is not null));
create policy "Members can read candidates" on public.experiment_candidates for select to authenticated
using (exists (select 1 from public.experiments where experiments.id = experiment_id and (select private.project_role(experiments.project_id)) is not null));
create policy "Members can read deployment history" on public.deployment_history for select to authenticated
using (exists (select 1 from public.deployments where deployments.id = deployment_id and (select private.project_role(deployments.project_id)) is not null));
create policy "Members can read batch predictions" on public.batch_predictions for select to authenticated
using (exists (select 1 from public.runs where runs.id = run_id and (select private.project_role(runs.project_id)) is not null));
create policy "Members can read workspace invitations" on public.workspace_invitations for select to authenticated
using ((select private.workspace_role(workspace_id)) = 'owner');
create policy "Members manage own notification preferences" on public.notification_preferences for all to authenticated
using (user_id = (select auth.uid()) and (select private.workspace_role(workspace_id)) is not null)
with check (user_id = (select auth.uid()) and (select private.workspace_role(workspace_id)) is not null);
create policy "Members can read own notifications" on public.notification_outbox for select to authenticated
using (user_id = (select auth.uid()) and (select private.workspace_role(workspace_id)) is not null);
create policy "Owners can read budgets" on public.workspace_budgets for select to authenticated
using ((select private.workspace_role(workspace_id)) = 'owner');
create policy "Owners can read usage" on public.usage_ledger for select to authenticated
using ((select private.workspace_role(workspace_id)) = 'owner');

grant select on public.run_approvals, public.analysis_plans, public.artifacts,
  public.provenance_manifests, public.analysis_outputs, public.experiments,
  public.experiment_candidates, public.model_versions, public.deployments,
  public.deployment_history, public.prediction_api_keys, public.prediction_events,
  public.batch_predictions, public.connections, public.workspace_invitations,
  public.notification_preferences, public.notification_outbox, public.workspace_budgets,
  public.usage_ledger, public.feature_flags to authenticated;
grant insert, update, delete on public.notification_preferences to authenticated;
grant all on all tables in schema public to service_role;
grant usage, select on all sequences in schema public to service_role;

insert into storage.buckets (id, name, public)
values ('artifacts', 'artifacts', false)
on conflict (id) do update set public = false;

create policy "Members can read project artifacts"
on storage.objects for select to authenticated
using (
  bucket_id = 'artifacts' and exists (
    select 1 from public.artifacts
    where artifacts.storage_path = storage.objects.name
      and (select private.project_role(artifacts.project_id)) is not null
  )
);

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
    'deployment.promote', 'prediction.batch', 'connector.import'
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
    p_command_type = 'connector.import'
    and not exists (select 1 from public.feature_flags where key = 'connectors' and enabled)
  ) then
    raise exception 'Product feature is disabled' using errcode = '22023';
  end if;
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
    if existing.command_type is distinct from p_command_type or existing.command_payload is distinct from p_payload then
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
  approval_required := p_command_type in (
    'analysis.python', 'training.start', 'model.register', 'deployment.promote',
    'prediction.batch', 'connector.import'
  );
  insert into public.runs (
    project_id, actor_id, command_type, command_payload, idempotency_key, status
  ) values (
    p_project_id, p_user_id, p_command_type, p_payload, p_idempotency_key,
    case when approval_required and coalesce((p_payload ->> 'approved')::boolean, false) is not true
      then 'waiting_approval' else 'queued' end
  ) returning * into created;
  if approval_required then
    insert into public.run_approvals (run_id, scope, reason, estimated_cost_usd, status, decided_by, decided_at)
    values (created.id, p_command_type, 'User submitted a compute or promotion command', 0,
      case when (p_payload ->> 'approved')::boolean then 'approved' else 'pending' end,
      case when (p_payload ->> 'approved')::boolean then p_user_id end,
      case when (p_payload ->> 'approved')::boolean then now() end);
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
      p_payload ->> 'name',
      '-- Python analysis --' || chr(10) || (p_payload ->> 'code'), p_user_id);
  elsif p_command_type = 'prediction.batch' then
    insert into public.batch_predictions (run_id, deployment_id, input_version_id)
    values (created.id, (p_payload ->> 'deployment_id')::uuid, (p_payload ->> 'dataset_version_id')::uuid);
  end if;
  return to_jsonb(created) || jsonb_build_object('created', true);
end;
$$;
revoke all on function public.submit_product_run(uuid, uuid, text, jsonb, text) from public, anon, authenticated;
grant execute on function public.submit_product_run(uuid, uuid, text, jsonb, text) to service_role;

create or replace function public.control_run(
  p_user_id uuid, p_run_id uuid, p_action text, p_reason text
) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare target public.runs%rowtype; retried public.runs%rowtype;
begin
  select runs.* into target from public.runs
  join public.projects on projects.id = runs.project_id
  join public.workspace_members on workspace_members.workspace_id = projects.workspace_id
    and workspace_members.user_id = p_user_id and workspace_members.role in ('owner', 'editor')
  where runs.id = p_run_id for update of runs;
  if target.id is null then raise exception 'Run is not available' using errcode = '42501'; end if;
  if p_action = 'cancel' then
    if target.status not in ('queued', 'waiting_approval', 'running') then
      raise exception 'Run cannot be cancelled' using errcode = '22023';
    end if;
    update public.experiments set status = 'cancelled', completed_at = now()
    where run_id = p_run_id and status in ('queued', 'running');
    update public.runs set status = 'cancelled', cancellation_requested_at = now(),
      completed_at = now(), error_message = left(p_reason, 500), updated_at = now()
    where id = p_run_id returning * into target;
    return to_jsonb(target);
  elsif p_action = 'retry' then
    if target.status not in ('failed', 'cancelled') then
      raise exception 'Only failed or cancelled runs can be retried' using errcode = '22023';
    end if;
    insert into public.runs (
      project_id, actor_id, command_type, command_payload, idempotency_key, parent_run_id
    ) values (
      target.project_id, p_user_id, target.command_type, target.command_payload,
      gen_random_uuid()::text, target.id
    ) returning * into retried;
    if retried.command_type in ('analysis.sql', 'analysis.python') then
      insert into public.analyses (
        project_id, dataset_version_id, run_id, name, sql, created_by
      ) values (
        retried.project_id, (retried.command_payload ->> 'dataset_version_id')::uuid,
        retried.id, retried.command_payload ->> 'name',
        case when retried.command_type = 'analysis.sql'
          then retried.command_payload ->> 'sql'
          else '-- Python analysis --' || chr(10) || (retried.command_payload ->> 'code') end,
        p_user_id
      );
    elsif retried.command_type = 'dataset.transform' then
      insert into public.dataset_transform_requests (
        run_id, source_version_id, name, sql, confirmed_at
      ) values (
        retried.id, (retried.command_payload ->> 'dataset_version_id')::uuid,
        retried.command_payload ->> 'name', retried.command_payload ->> 'sql', now()
      );
    elsif retried.command_type = 'training.start' then
      insert into public.training_run_requests (run_id, config)
      values (retried.id, retried.command_payload -> 'config');
      insert into public.experiments (
        project_id, dataset_version_id, run_id, name, task, target_column,
        config, primary_metric, created_by
      ) values (
        retried.project_id, (retried.command_payload ->> 'dataset_version_id')::uuid,
        retried.id, retried.command_payload ->> 'name',
        retried.command_payload #>> '{config,task}',
        retried.command_payload #>> '{config,target}', retried.command_payload -> 'config',
        retried.command_payload #>> '{config,primary_metric}', p_user_id
      );
    elsif retried.command_type = 'prediction.batch' then
      insert into public.batch_predictions (run_id, deployment_id, input_version_id)
      values (
        retried.id, (retried.command_payload ->> 'deployment_id')::uuid,
        (retried.command_payload ->> 'dataset_version_id')::uuid
      );
    end if;
    return to_jsonb(retried);
  end if;
  raise exception 'Invalid run action' using errcode = '22023';
end;
$$;
revoke all on function public.control_run(uuid, uuid, text, text) from public, anon, authenticated;
grant execute on function public.control_run(uuid, uuid, text, text) to service_role;

create or replace function public.approve_run(
  p_user_id uuid, p_run_id uuid, p_reason text
) returns jsonb language plpgsql security definer set search_path = '' as $$
declare target public.runs%rowtype;
begin
  select runs.* into target from public.runs
  join public.projects on projects.id = runs.project_id
  join public.workspace_members on workspace_members.workspace_id = projects.workspace_id
    and workspace_members.user_id = p_user_id and workspace_members.role in ('owner', 'editor')
  where runs.id = p_run_id for update of runs;
  if target.id is null then raise exception 'Run is not available' using errcode = '42501'; end if;
  if target.status is distinct from 'waiting_approval' then
    raise exception 'Run is not waiting for approval' using errcode = '22023';
  end if;
  update public.run_approvals set status = 'approved', reason = left(p_reason, 500),
    decided_by = p_user_id, decided_at = now() where run_id = p_run_id and status = 'pending';
  if not found then raise exception 'Approval is not pending' using errcode = '22023'; end if;
  update public.runs set status = 'queued', updated_at = now() where id = p_run_id returning * into target;
  return to_jsonb(target);
end;
$$;
revoke all on function public.approve_run(uuid, uuid, text) from public, anon, authenticated;
grant execute on function public.approve_run(uuid, uuid, text) to service_role;

create or replace function public.get_product_studio(p_user_id uuid, p_project_id uuid)
returns jsonb language sql security definer set search_path = '' stable as $$
  select case when exists (
    select 1 from public.projects join public.workspace_members
      on workspace_members.workspace_id = projects.workspace_id
    where projects.id = p_project_id and workspace_members.user_id = p_user_id
  ) then jsonb_build_object(
    'runs', coalesce((select jsonb_agg(to_jsonb(r) order by r.created_at desc)
      from (select * from public.runs where project_id = p_project_id order by created_at desc limit 50) r), '[]'::jsonb),
    'plans', coalesce((select jsonb_agg(to_jsonb(p) order by p.created_at desc)
      from public.analysis_plans p where p.project_id = p_project_id), '[]'::jsonb),
    'experiments', coalesce((select jsonb_agg(to_jsonb(e) order by e.created_at desc)
      from public.experiments e where e.project_id = p_project_id), '[]'::jsonb),
    'candidates', coalesce((select jsonb_agg(to_jsonb(c) order by c.rank)
      from public.experiment_candidates c join public.experiments e on e.id = c.experiment_id
      where e.project_id = p_project_id), '[]'::jsonb),
    'models', coalesce((select jsonb_agg(to_jsonb(m) order by m.created_at desc)
      from public.model_versions m where m.project_id = p_project_id), '[]'::jsonb),
    'deployments', coalesce((select jsonb_agg(to_jsonb(d) order by d.created_at desc)
      from public.deployments d where d.project_id = p_project_id), '[]'::jsonb),
    'connections', coalesce((select jsonb_agg(to_jsonb(c) - 'encrypted_credentials' order by c.created_at desc)
      from public.connections c where c.project_id = p_project_id), '[]'::jsonb)
  ) else null end;
$$;
revoke all on function public.get_product_studio(uuid, uuid) from public, anon, authenticated;
grant execute on function public.get_product_studio(uuid, uuid) to service_role;

create or replace function public.get_artifact_for_user(p_user_id uuid, p_artifact_id uuid)
returns jsonb language sql security definer set search_path = '' stable as $$
  select to_jsonb(artifacts) from public.artifacts
  join public.projects on projects.id = artifacts.project_id
  join public.workspace_members on workspace_members.workspace_id = projects.workspace_id
    and workspace_members.user_id = p_user_id
  where artifacts.id = p_artifact_id and projects.archived_at is null;
$$;
revoke all on function public.get_artifact_for_user(uuid, uuid) from public, anon, authenticated;
grant execute on function public.get_artifact_for_user(uuid, uuid) to service_role;

create or replace function public.accept_workspace_invitation(
  p_user_id uuid, p_token_hash text, p_email text
) returns jsonb language plpgsql security definer set search_path = '' as $$
declare invitation public.workspace_invitations%rowtype;
begin
  select * into invitation from public.workspace_invitations
  where token_hash = p_token_hash and accepted_at is null and expires_at > now()
  for update;
  if invitation.id is null or lower(invitation.email) is distinct from lower(p_email) then
    raise exception 'Invitation is invalid or expired' using errcode = 'P0002';
  end if;
  insert into public.workspace_members (workspace_id, user_id, role)
  values (invitation.workspace_id, p_user_id, invitation.role)
  on conflict (workspace_id, user_id) do update set role = excluded.role;
  update public.workspace_invitations set accepted_at = now() where id = invitation.id;
  return jsonb_build_object('workspace_id', invitation.workspace_id, 'role', invitation.role);
end;
$$;
revoke all on function public.accept_workspace_invitation(uuid, text, text) from public, anon, authenticated;
grant execute on function public.accept_workspace_invitation(uuid, text, text) to service_role;

create or replace function public.complete_product_run(p_run_id uuid, p_result jsonb)
returns boolean language plpgsql security definer set search_path = '' as $$
declare target public.runs%rowtype; experiment public.experiments%rowtype;
  candidate jsonb; output jsonb; artifact jsonb; recorded_artifact_id uuid;
  chosen public.experiment_candidates%rowtype; model public.model_versions%rowtype;
  deployment public.deployments%rowtype; next_version integer; new_dataset_id uuid;
begin
  if jsonb_typeof(p_result) is distinct from 'object'
    or pg_catalog.octet_length(p_result::text) > 1048576 then
    raise exception 'Invalid product result' using errcode = '22023';
  end if;
  select * into target from public.runs where id = p_run_id for update;
  if target.id is null then return false; end if;
  if target.status = 'succeeded' then return true; end if;
  if target.status is distinct from 'running' then return false; end if;

  for artifact in select value from jsonb_array_elements(coalesce(p_result -> 'artifacts', '[]'::jsonb)) loop
    insert into public.artifacts (
      project_id, run_id, kind, storage_path, checksum_sha256,
      media_type, size_bytes, metadata
    ) values (
      target.project_id, target.id, artifact ->> 'kind', artifact ->> 'storage_path',
      artifact ->> 'checksum_sha256', artifact ->> 'media_type',
      (artifact ->> 'size_bytes')::bigint, coalesce(artifact -> 'metadata', '{}'::jsonb)
    ) on conflict (storage_path) do nothing;
  end loop;

  if target.command_type = 'analysis.python' then
    for output in select value from jsonb_array_elements(coalesce(p_result -> 'outputs', '[]'::jsonb)) loop
      select id into recorded_artifact_id from public.artifacts
      where storage_path = output ->> 'artifact_storage_path';
      insert into public.analysis_outputs (analysis_id, run_id, position, output_type, payload, artifact_id)
      select analyses.id, target.id, (output ->> 'position')::integer,
        output ->> 'output_type', output -> 'payload', recorded_artifact_id
      from public.analyses where analyses.run_id = target.id
      on conflict (run_id, position) do nothing;
    end loop;
  elsif target.command_type = 'training.start' then
    select * into experiment from public.experiments where run_id = target.id;
    for candidate in select value from jsonb_array_elements(coalesce(p_result -> 'candidates', '[]'::jsonb)) loop
      select id into recorded_artifact_id from public.artifacts
      where storage_path = candidate ->> 'artifact_storage_path';
      insert into public.experiment_candidates (
        experiment_id, rank, algorithm, metrics, model_artifact_id, runtime_ms
      ) values (
        experiment.id, (candidate ->> 'rank')::integer, candidate ->> 'algorithm',
        candidate -> 'metrics', recorded_artifact_id, (candidate ->> 'runtime_ms')::bigint
      ) on conflict (experiment_id, rank) do nothing;
    end loop;
    update public.experiments set status = 'succeeded', completed_at = now()
    where id = experiment.id;
    insert into public.resource_lineage (
      project_id, upstream_type, upstream_id, downstream_type, downstream_id, relationship
    ) values (
      target.project_id, 'dataset_version', experiment.dataset_version_id::text,
      'experiment', experiment.id::text, 'trained'
    ) on conflict do nothing;
  elsif target.command_type = 'model.register' then
    select experiment_candidates.* into chosen from public.experiment_candidates
    join public.experiments on experiments.id = experiment_candidates.experiment_id
    where experiment_candidates.id = (target.command_payload ->> 'candidate_id')::uuid
      and experiments.id = (target.command_payload ->> 'experiment_id')::uuid
      and experiments.project_id = target.project_id;
    if chosen.id is null or chosen.model_artifact_id is null then
      raise exception 'Candidate model is not available' using errcode = '22023';
    end if;
    select coalesce(max(version), 0) + 1 into next_version from public.model_versions
    where project_id = target.project_id and name = target.command_payload ->> 'name';
    insert into public.model_versions (
      project_id, experiment_id, candidate_id, name, version, task,
      input_schema, output_schema, model_artifact_id, checksum_sha256, created_by
    ) select target.project_id, experiments.id, chosen.id,
      target.command_payload ->> 'name', next_version, experiments.task,
      coalesce(p_result -> 'input_schema', '{}'::jsonb),
      coalesce(p_result -> 'output_schema', '{}'::jsonb), chosen.model_artifact_id,
      artifacts.checksum_sha256, target.actor_id
    from public.experiments join public.artifacts on artifacts.id = chosen.model_artifact_id
    where experiments.id = chosen.experiment_id returning * into model;
    insert into public.resource_lineage (
      project_id, upstream_type, upstream_id, downstream_type, downstream_id, relationship
    ) values (target.project_id, 'experiment', chosen.experiment_id::text,
      'model', model.id::text, 'registered') on conflict do nothing;
  elsif target.command_type = 'deployment.promote' then
    select * into model from public.model_versions
    where id = (target.command_payload ->> 'model_version_id')::uuid
      and project_id = target.project_id;
    if model.id is null then raise exception 'Model is not available' using errcode = '22023'; end if;
    if target.command_payload ->> 'deployment_id' is not null then
      select * into deployment from public.deployments
      where id = (target.command_payload ->> 'deployment_id')::uuid
        and project_id = target.project_id for update;
      update public.deployments set active_model_version_id = model.id,
        status = 'active', updated_at = now() where id = deployment.id returning * into deployment;
    else
      insert into public.deployments (project_id, name, active_model_version_id, status)
      values (target.project_id, target.command_payload ->> 'name', model.id, 'active')
      on conflict (project_id, name) do update set active_model_version_id = excluded.active_model_version_id,
        status = 'active', updated_at = now() returning * into deployment;
    end if;
    insert into public.deployment_history (deployment_id, model_version_id, action, run_id, actor_id)
    values (
      deployment.id, model.id,
      coalesce(target.command_payload ->> 'action', 'promoted'),
      target.id, target.actor_id
    );
  elsif target.command_type = 'prediction.batch' then
    select id into recorded_artifact_id from public.artifacts
    where storage_path = p_result ->> 'artifact_storage_path';
    insert into public.datasets (project_id, name, slug) values (
      target.project_id, target.command_payload ->> 'name',
      'batch-' || replace(target.id::text, '-', '')
    ) returning id into new_dataset_id;
    insert into public.dataset_versions (
      id, dataset_id, version_number, status, source_filename, source_format,
      source_path, normalized_path, row_count, column_count, size_bytes,
      completeness, duplicate_percentage, preview, created_by, parent_version_id,
      ingestion_step, ingestion_progress, ingestion_started_at, ingestion_completed_at,
      ingestion_runtime_ms, health_status
    ) values (
      target.id, new_dataset_id, 1, 'ready', 'predictions.parquet', 'parquet',
      p_result ->> 'dataset_storage_path', p_result ->> 'dataset_storage_path',
      (p_result ->> 'row_count')::bigint, (p_result ->> 'column_count')::integer,
      (p_result ->> 'size_bytes')::bigint, 100, 0, '[]'::jsonb, target.actor_id,
      (target.command_payload ->> 'dataset_version_id')::uuid,
      'ready', 100, coalesce(target.started_at, now()), now(),
      greatest(0, floor(extract(epoch from (now() - coalesce(target.started_at, now()))) * 1000)::bigint),
      'unavailable'
    );
    update public.batch_predictions set artifact_id = recorded_artifact_id,
      output_version_id = target.id where run_id = target.id;
    insert into public.resource_lineage (
      project_id, upstream_type, upstream_id, downstream_type, downstream_id, relationship
    ) values (
      target.project_id, 'dataset_version', target.command_payload ->> 'dataset_version_id',
      'dataset_version', target.id::text, 'batch_predicted'
    ) on conflict do nothing;
  elsif target.command_type = 'connector.import' then
    insert into public.datasets (project_id, name, slug) values (
      target.project_id, target.command_payload ->> 'name',
      'connector-' || replace(target.id::text, '-', '')
    ) returning id into new_dataset_id;
    insert into public.dataset_versions (
      id, dataset_id, version_number, status, source_filename, source_format,
      source_path, normalized_path, row_count, column_count, size_bytes,
      completeness, duplicate_percentage, preview, created_by,
      ingestion_step, ingestion_progress, ingestion_started_at, ingestion_completed_at,
      ingestion_runtime_ms, health_status
    ) values (
      target.id, new_dataset_id, 1, 'ready', 'connector.parquet', 'parquet',
      p_result ->> 'dataset_storage_path', p_result ->> 'dataset_storage_path',
      (p_result ->> 'row_count')::bigint, (p_result ->> 'column_count')::integer,
      (p_result ->> 'size_bytes')::bigint, 100, 0, '[]'::jsonb, target.actor_id,
      'ready', 100, coalesce(target.started_at, now()), now(),
      greatest(0, floor(extract(epoch from (now() - coalesce(target.started_at, now()))) * 1000)::bigint),
      'unavailable'
    );
    insert into public.resource_lineage (
      project_id, upstream_type, upstream_id, downstream_type, downstream_id, relationship
    ) values (
      target.project_id, 'source', target.command_payload ->> 'connection_id',
      'dataset_version', target.id::text, 'imported'
    ) on conflict do nothing;
  end if;

  insert into public.provenance_manifests (project_id, run_id, manifest, checksum_sha256)
  values (
    target.project_id, target.id, p_result -> 'provenance',
    encode(extensions.digest(convert_to((p_result -> 'provenance')::text, 'UTF8'), 'sha256'), 'hex')
  ) on conflict (run_id) do nothing;
  update public.runs set status = 'succeeded', completed_at = now(), updated_at = now(),
    runtime_ms = greatest(0, floor(extract(epoch from (now() - coalesce(started_at, now()))) * 1000)::bigint),
    input_cost_usd = coalesce((p_result ->> 'cost_usd')::numeric, 0),
    failure_category = null, error_message = null
  where id = target.id;
  return true;
end;
$$;
revoke all on function public.complete_product_run(uuid, jsonb) from public, anon, authenticated;
grant execute on function public.complete_product_run(uuid, jsonb) to service_role;

create or replace function public.fail_run(
  p_run_id uuid, p_failure_category text, p_error_message text
) returns void language plpgsql security definer set search_path = '' as $$
declare target public.runs%rowtype; output_id uuid;
begin
  select * into target from public.runs where id = p_run_id for update;
  if target.id is null or target.status in ('succeeded', 'failed', 'cancelled') then return; end if;
  select output_version_id into output_id from public.dataset_transform_requests
  where run_id = p_run_id;
  if output_id is not null then
    update public.dataset_versions set status = 'failed', ingestion_step = 'failed',
      error_message = 'Dataset transformation failed.', failure_category = 'internal',
      failure_code = 'internal', ingestion_completed_at = now(),
      ingestion_runtime_ms = greatest(0, floor(extract(epoch from (
        now() - coalesce(ingestion_started_at, now())
      )) * 1000)::bigint)
    where id = output_id and status = 'processing';
  end if;
  update public.experiments set status = 'failed', completed_at = now()
  where run_id = p_run_id and status in ('queued', 'running');
  update public.runs set status = 'failed', completed_at = now(), updated_at = now(),
    runtime_ms = greatest(0, floor(extract(epoch from (
      now() - coalesce(started_at, now())
    )) * 1000)::bigint), failure_category = left(p_failure_category, 100),
    error_message = left(p_error_message, 500)
  where id = p_run_id;
end;
$$;
revoke all on function public.fail_run(uuid, text, text) from public, anon, authenticated;
grant execute on function public.fail_run(uuid, text, text) to service_role;
