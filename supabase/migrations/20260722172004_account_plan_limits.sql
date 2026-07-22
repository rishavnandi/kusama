-- Account plans change resource capacity only. Every plan retains the complete
-- analysis, model-building, registry, deployment, and connector feature set.

alter table public.workspaces
  add column if not exists billing_owner_id uuid references auth.users(id) on delete restrict;

update public.workspaces as workspaces
set billing_owner_id = (
  select workspace_members.user_id
  from public.workspace_members
  where workspace_members.workspace_id = workspaces.id
    and workspace_members.role = 'owner'
  order by workspace_members.created_at, workspace_members.user_id
  limit 1
)
where workspaces.billing_owner_id is null;

create index if not exists workspaces_billing_owner_idx
  on public.workspaces(billing_owner_id, created_at, id);

create table public.account_entitlements (
  user_id uuid primary key references auth.users(id) on delete cascade,
  plan text not null default 'free' check (plan in ('free', 'pro')),
  subscription_status text not null default 'inactive' check (
    subscription_status in (
      'inactive', 'incomplete', 'incomplete_expired', 'trialing', 'active',
      'past_due', 'canceled', 'unpaid', 'paused'
    )
  ),
  stripe_customer_id text unique,
  stripe_subscription_id text unique,
  updated_at timestamptz not null default now()
);

alter table public.account_entitlements enable row level security;

create policy "Users can read their account entitlement"
on public.account_entitlements for select to authenticated
using ((select auth.uid()) = user_id);

grant select on public.account_entitlements to authenticated;
grant all on public.account_entitlements to service_role;

create trigger account_entitlements_set_updated_at
before update on public.account_entitlements
for each row execute function private.set_updated_at();

create or replace function private.account_resource_limits(p_user_id uuid)
returns table(plan text, workspace_limit integer, project_limit integer)
language sql
stable
security definer
set search_path = ''
as $$
  select
    case
      when account_entitlements.plan = 'pro'
        and account_entitlements.subscription_status in ('active', 'trialing')
      then 'pro'
      else 'free'
    end,
    case
      when account_entitlements.plan = 'pro'
        and account_entitlements.subscription_status in ('active', 'trialing')
      then 5
      else 1
    end,
    case
      when account_entitlements.plan = 'pro'
        and account_entitlements.subscription_status in ('active', 'trialing')
      then 5
      else 1
    end
  from (select 1) as fallback
  left join public.account_entitlements
    on account_entitlements.user_id = p_user_id;
$$;

revoke all on function private.account_resource_limits(uuid)
  from public, anon, authenticated;

create or replace function public.ensure_personal_project(p_user_id uuid)
returns table(workspace_id uuid, project_id uuid, role text)
language plpgsql
security definer
set search_path = ''
as $$
declare
  personal_project_id uuid;
  member_role text;
begin
  if not exists (select 1 from auth.users where users.id = p_user_id) then
    raise exception 'User does not exist' using errcode = '23503';
  end if;

  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(p_user_id::text, 0)
  );
  perform pg_catalog.set_config('request.jwt.claim.sub', p_user_id::text, true);

  insert into public.workspaces (id, name, billing_owner_id)
  values (p_user_id, 'Personal workspace', p_user_id)
  on conflict (id) do update set
    billing_owner_id = coalesce(
      public.workspaces.billing_owner_id,
      excluded.billing_owner_id
    );

  select workspace_members.role into member_role
  from public.workspace_members
  where workspace_members.workspace_id = p_user_id
    and workspace_members.user_id = p_user_id;

  if member_role is null and not exists (
    select 1 from public.workspace_members
    where workspace_members.workspace_id = p_user_id
  ) then
    insert into public.workspace_members (workspace_id, user_id, role)
    values (p_user_id, p_user_id, 'owner');
    member_role := 'owner';
  elsif member_role is null then
    raise exception 'User is not a workspace member' using errcode = '42501';
  end if;

  select projects.id into personal_project_id
  from public.projects
  where projects.workspace_id = p_user_id
    and projects.archived_at is null
  order by projects.created_at, projects.id
  limit 1;

  if personal_project_id is null then
    insert into public.projects (workspace_id, name)
    values (p_user_id, 'Personal project')
    returning projects.id into personal_project_id;
  end if;

  return query
  select p_user_id, personal_project_id, member_role;
end;
$$;

revoke all on function public.ensure_personal_project(uuid)
  from public, anon, authenticated;
grant execute on function public.ensure_personal_project(uuid) to service_role;

create or replace function public.get_account_entitlement(p_user_id uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  limits record;
  workspace_count integer;
  project_count integer;
begin
  if not exists (select 1 from auth.users where users.id = p_user_id) then
    raise exception 'User does not exist' using errcode = '23503';
  end if;

  select * into limits from private.account_resource_limits(p_user_id);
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
    'projects_used', project_count
  );
end;
$$;

revoke all on function public.get_account_entitlement(uuid)
  from public, anon, authenticated;
grant execute on function public.get_account_entitlement(uuid) to service_role;

create or replace function public.create_workspace_with_project(
  p_user_id uuid,
  p_workspace_name text,
  p_project_name text
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  limits record;
  workspace_count integer;
  project_count integer;
  new_workspace_id uuid;
  new_project_id uuid;
begin
  if length(trim(p_workspace_name)) not between 1 and 100
    or length(trim(p_project_name)) not between 1 and 100 then
    raise exception 'Names must contain between 1 and 100 characters'
      using errcode = '22023';
  end if;
  if not exists (select 1 from auth.users where users.id = p_user_id) then
    raise exception 'User does not exist' using errcode = '23503';
  end if;

  perform public.ensure_personal_project(p_user_id);
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(p_user_id::text, 0)
  );
  select * into limits from private.account_resource_limits(p_user_id);
  select count(*) into workspace_count
  from public.workspaces
  where workspaces.billing_owner_id = p_user_id;
  if workspace_count >= limits.workspace_limit then
    raise exception 'Workspace plan limit reached' using errcode = 'P0001';
  end if;
  select count(*) into project_count
  from public.projects
  join public.workspaces on workspaces.id = projects.workspace_id
  where workspaces.billing_owner_id = p_user_id
    and projects.archived_at is null;
  if project_count >= limits.project_limit then
    raise exception 'Project plan limit reached' using errcode = 'P0001';
  end if;

  perform pg_catalog.set_config('request.jwt.claim.sub', p_user_id::text, true);
  insert into public.workspaces (name, billing_owner_id)
  values (trim(p_workspace_name), p_user_id)
  returning id into new_workspace_id;
  insert into public.workspace_members (workspace_id, user_id, role)
  values (new_workspace_id, p_user_id, 'owner');
  insert into public.projects (workspace_id, name)
  values (new_workspace_id, trim(p_project_name))
  returning id into new_project_id;
  insert into public.user_project_preferences (user_id, active_project_id)
  values (p_user_id, new_project_id)
  on conflict (user_id) do update
    set active_project_id = excluded.active_project_id;
  return new_project_id;
end;
$$;

create or replace function public.create_project(
  p_user_id uuid,
  p_workspace_id uuid,
  p_name text
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  billing_owner uuid;
  limits record;
  member_role text;
  project_count integer;
  new_project_id uuid;
begin
  if length(trim(p_name)) not between 1 and 100 then
    raise exception 'Project name must contain between 1 and 100 characters'
      using errcode = '22023';
  end if;
  select workspace_members.role, workspaces.billing_owner_id
  into member_role, billing_owner
  from public.workspace_members
  join public.workspaces on workspaces.id = workspace_members.workspace_id
  where workspace_members.workspace_id = p_workspace_id
    and workspace_members.user_id = p_user_id;
  if member_role is null then
    raise exception 'Workspace not found' using errcode = 'P0002';
  end if;
  if member_role not in ('owner', 'editor') then
    raise exception 'Workspace write access is required' using errcode = '42501';
  end if;
  if billing_owner is null then
    raise exception 'Workspace billing owner is not configured' using errcode = '23514';
  end if;

  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(billing_owner::text, 0)
  );
  select * into limits from private.account_resource_limits(billing_owner);
  select count(*) into project_count
  from public.projects
  join public.workspaces on workspaces.id = projects.workspace_id
  where workspaces.billing_owner_id = billing_owner
    and projects.archived_at is null;
  if project_count >= limits.project_limit then
    raise exception 'Project plan limit reached' using errcode = 'P0001';
  end if;

  perform pg_catalog.set_config('request.jwt.claim.sub', p_user_id::text, true);
  insert into public.projects (workspace_id, name)
  values (p_workspace_id, trim(p_name))
  returning id into new_project_id;
  insert into public.user_project_preferences (user_id, active_project_id)
  values (p_user_id, new_project_id)
  on conflict (user_id) do update
    set active_project_id = excluded.active_project_id;
  return new_project_id;
end;
$$;

revoke all on function public.create_workspace_with_project(uuid, text, text)
  from public, anon, authenticated;
revoke all on function public.create_project(uuid, uuid, text)
  from public, anon, authenticated;
grant execute on function public.create_workspace_with_project(uuid, text, text)
  to service_role;
grant execute on function public.create_project(uuid, uuid, text)
  to service_role;
