alter table public.projects
  add column archived_at timestamptz,
  add column updated_at timestamptz not null default now();

create index projects_workspace_active_idx
  on public.projects(workspace_id, created_at, id)
  where archived_at is null;

create trigger projects_set_updated_at
before update on public.projects
for each row execute function private.set_updated_at();

create table public.user_project_preferences (
  user_id uuid primary key references auth.users(id) on delete cascade,
  active_project_id uuid not null references public.projects(id) on delete restrict,
  updated_at timestamptz not null default now()
);

alter table public.user_project_preferences enable row level security;

create policy "Users can read their active project"
on public.user_project_preferences for select to authenticated
using ((select auth.uid()) = user_id);

create policy "Users can update their active project"
on public.user_project_preferences for update to authenticated
using ((select auth.uid()) = user_id)
with check (
  (select auth.uid()) = user_id
  and (select private.project_role(active_project_id)) is not null
);

grant select, update on table public.user_project_preferences to authenticated;
grant all on table public.user_project_preferences to service_role;

create trigger user_project_preferences_set_updated_at
before update on public.user_project_preferences
for each row execute function private.set_updated_at();

create or replace function private.project_role(p_project_id uuid)
returns text
language sql
stable
security definer
set search_path = ''
as $$
  select workspace_members.role
  from public.projects
  join public.workspace_members
    on workspace_members.workspace_id = projects.workspace_id
  where projects.id = p_project_id
    and projects.archived_at is null
    and workspace_members.user_id = (select auth.uid());
$$;

create or replace function private.dataset_role(p_dataset_id uuid)
returns text
language sql
stable
security definer
set search_path = ''
as $$
  select workspace_members.role
  from public.datasets
  join public.projects on projects.id = datasets.project_id
  join public.workspace_members
    on workspace_members.workspace_id = projects.workspace_id
  where datasets.id = p_dataset_id
    and projects.archived_at is null
    and workspace_members.user_id = (select auth.uid());
$$;

create or replace function private.dataset_version_role(p_version_id uuid)
returns text
language sql
stable
security definer
set search_path = ''
as $$
  select workspace_members.role
  from public.dataset_versions
  join public.datasets on datasets.id = dataset_versions.dataset_id
  join public.projects on projects.id = datasets.project_id
  join public.workspace_members
    on workspace_members.workspace_id = projects.workspace_id
  where dataset_versions.id = p_version_id
    and projects.archived_at is null
    and workspace_members.user_id = (select auth.uid());
$$;

create or replace function private.agent_thread_role(p_thread_id uuid)
returns text
language sql
stable
security definer
set search_path = ''
as $$
  select workspace_members.role
  from public.agent_threads
  join public.dataset_versions
    on dataset_versions.id = agent_threads.dataset_version_id
  join public.datasets on datasets.id = dataset_versions.dataset_id
  join public.projects on projects.id = datasets.project_id
  join public.workspace_members
    on workspace_members.workspace_id = projects.workspace_id
  where agent_threads.id = p_thread_id
    and projects.archived_at is null
    and workspace_members.user_id = (select auth.uid());
$$;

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

  insert into public.workspaces (id, name)
  values (p_user_id, 'Personal workspace')
  on conflict (id) do nothing;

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

create or replace function public.ensure_user_project_context(p_user_id uuid)
returns table(
  workspace_id uuid,
  workspace_name text,
  project_id uuid,
  project_name text,
  role text
)
language plpgsql
security definer
set search_path = ''
as $$
declare
  selected_project_id uuid;
begin
  perform public.ensure_personal_project(p_user_id);

  select preferences.active_project_id into selected_project_id
  from public.user_project_preferences as preferences
  join public.projects
    on projects.id = preferences.active_project_id
    and projects.archived_at is null
  join public.workspace_members
    on workspace_members.workspace_id = projects.workspace_id
    and workspace_members.user_id = p_user_id
  where preferences.user_id = p_user_id;

  if selected_project_id is null then
    select projects.id into selected_project_id
    from public.projects
    join public.workspace_members
      on workspace_members.workspace_id = projects.workspace_id
    where workspace_members.user_id = p_user_id
      and projects.archived_at is null
    order by
      case when projects.workspace_id = p_user_id then 0 else 1 end,
      projects.created_at,
      projects.id
    limit 1;

    insert into public.user_project_preferences (user_id, active_project_id)
    values (p_user_id, selected_project_id)
    on conflict (user_id) do update
      set active_project_id = excluded.active_project_id;
  end if;

  return query
  select
    workspaces.id,
    workspaces.name,
    projects.id,
    projects.name,
    workspace_members.role
  from public.projects
  join public.workspaces on workspaces.id = projects.workspace_id
  join public.workspace_members
    on workspace_members.workspace_id = workspaces.id
  where projects.id = selected_project_id
    and workspace_members.user_id = p_user_id;
end;
$$;

create or replace function public.activate_project(
  p_user_id uuid,
  p_project_id uuid
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if not exists (
    select 1
    from public.projects
    join public.workspace_members
      on workspace_members.workspace_id = projects.workspace_id
    where projects.id = p_project_id
      and projects.archived_at is null
      and workspace_members.user_id = p_user_id
  ) then
    raise exception 'Project not found' using errcode = 'P0002';
  end if;

  insert into public.user_project_preferences (user_id, active_project_id)
  values (p_user_id, p_project_id)
  on conflict (user_id) do update
    set active_project_id = excluded.active_project_id;
end;
$$;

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

  perform pg_catalog.set_config('request.jwt.claim.sub', p_user_id::text, true);
  insert into public.workspaces (name)
  values (trim(p_workspace_name))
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
  member_role text;
  new_project_id uuid;
begin
  if length(trim(p_name)) not between 1 and 100 then
    raise exception 'Project name must contain between 1 and 100 characters'
      using errcode = '22023';
  end if;
  select workspace_members.role into member_role
  from public.workspace_members
  where workspace_members.workspace_id = p_workspace_id
    and workspace_members.user_id = p_user_id;
  if member_role is null then
    raise exception 'Workspace not found' using errcode = 'P0002';
  end if;
  if member_role not in ('owner', 'editor') then
    raise exception 'Workspace write access is required' using errcode = '42501';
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

create or replace function public.rename_project(
  p_user_id uuid,
  p_project_id uuid,
  p_name text
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  member_role text;
begin
  if length(trim(p_name)) not between 1 and 100 then
    raise exception 'Project name must contain between 1 and 100 characters'
      using errcode = '22023';
  end if;
  select workspace_members.role into member_role
  from public.projects
  join public.workspace_members
    on workspace_members.workspace_id = projects.workspace_id
  where projects.id = p_project_id
    and projects.archived_at is null
    and workspace_members.user_id = p_user_id;
  if member_role is null then
    raise exception 'Project not found' using errcode = 'P0002';
  end if;
  if member_role not in ('owner', 'editor') then
    raise exception 'Workspace write access is required' using errcode = '42501';
  end if;

  perform pg_catalog.set_config('request.jwt.claim.sub', p_user_id::text, true);
  update public.projects set name = trim(p_name) where id = p_project_id;
end;
$$;

create or replace function public.archive_project(
  p_user_id uuid,
  p_project_id uuid
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  member_role text;
  fallback_project_id uuid;
  archived_workspace_id uuid;
begin
  select workspace_members.role, projects.workspace_id
    into member_role, archived_workspace_id
  from public.projects
  join public.workspace_members
    on workspace_members.workspace_id = projects.workspace_id
  where projects.id = p_project_id
    and projects.archived_at is null
    and workspace_members.user_id = p_user_id;
  if member_role is null then
    raise exception 'Project not found' using errcode = 'P0002';
  end if;
  if member_role not in ('owner', 'editor') then
    raise exception 'Workspace write access is required' using errcode = '42501';
  end if;

  perform pg_catalog.set_config('request.jwt.claim.sub', p_user_id::text, true);
  update public.projects set archived_at = now() where id = p_project_id;

  if exists (
    select 1 from public.user_project_preferences
    where user_id = p_user_id and active_project_id = p_project_id
  ) then
    select projects.id into fallback_project_id
    from public.projects
    join public.workspace_members
      on workspace_members.workspace_id = projects.workspace_id
    where workspace_members.user_id = p_user_id
      and projects.archived_at is null
    order by
      case when projects.workspace_id = archived_workspace_id then 0 else 1 end,
      projects.created_at,
      projects.id
    limit 1;

    if fallback_project_id is null then
      delete from public.user_project_preferences where user_id = p_user_id;
    else
      update public.user_project_preferences
      set active_project_id = fallback_project_id
      where user_id = p_user_id;
    end if;
  end if;
end;
$$;

create or replace function public.get_project_catalog(p_user_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  context record;
  result jsonb;
begin
  select * into context from public.ensure_user_project_context(p_user_id);

  select jsonb_build_object(
    'active', jsonb_build_object(
      'workspace_id', context.workspace_id,
      'workspace_name', context.workspace_name,
      'project_id', context.project_id,
      'project_name', context.project_name,
      'role', context.role
    ),
    'workspaces', coalesce((
      select jsonb_agg(
        jsonb_build_object(
          'id', workspaces.id,
          'name', workspaces.name,
          'role', workspace_members.role,
          'projects', coalesce((
            select jsonb_agg(
              jsonb_build_object('id', projects.id, 'name', projects.name)
              order by projects.created_at, projects.id
            )
            from public.projects
            where projects.workspace_id = workspaces.id
              and projects.archived_at is null
          ), '[]'::jsonb)
        ) order by workspaces.created_at, workspaces.id
      )
      from public.workspace_members
      join public.workspaces
        on workspaces.id = workspace_members.workspace_id
      where workspace_members.user_id = p_user_id
    ), '[]'::jsonb),
    'datasets', coalesce((
      select jsonb_agg(
        jsonb_build_object(
          'id', datasets.id,
          'name', datasets.name,
          'slug', datasets.slug,
          'version_id', latest.id,
          'version_number', latest.version_number,
          'status', latest.status,
          'row_count', latest.row_count,
          'column_count', latest.column_count,
          'created_at', datasets.created_at
        ) order by datasets.created_at desc, datasets.id
      )
      from public.datasets
      left join lateral (
        select dataset_versions.*
        from public.dataset_versions
        where dataset_versions.dataset_id = datasets.id
        order by dataset_versions.version_number desc
        limit 1
      ) as latest on true
      where datasets.project_id = context.project_id
    ), '[]'::jsonb),
    'analyses', coalesce((
      select jsonb_agg(
        jsonb_build_object(
          'id', agent_threads.id,
          'title', agent_threads.title,
          'dataset_name', datasets.name,
          'version_id', dataset_versions.id,
          'updated_at', agent_threads.updated_at
        ) order by agent_threads.updated_at desc, agent_threads.id
      )
      from public.agent_threads
      join public.dataset_versions
        on dataset_versions.id = agent_threads.dataset_version_id
      join public.datasets on datasets.id = dataset_versions.dataset_id
      where datasets.project_id = context.project_id
        and agent_threads.owner_id = p_user_id
    ), '[]'::jsonb),
    'activity', coalesce((
      select jsonb_agg(
        jsonb_build_object(
          'id', activity.id,
          'action', activity.action,
          'label', activity.label,
          'created_at', activity.created_at
        ) order by activity.created_at desc, activity.id
      )
      from (
        select 'dataset:' || datasets.id::text as id,
          'dataset.created' as action,
          datasets.name as label,
          datasets.created_at
        from public.datasets
        where datasets.project_id = context.project_id
        union all
        select 'analysis:' || agent_threads.id::text,
          'analysis.created',
          agent_threads.title,
          agent_threads.created_at
        from public.agent_threads
        join public.dataset_versions
          on dataset_versions.id = agent_threads.dataset_version_id
        join public.datasets on datasets.id = dataset_versions.dataset_id
        where datasets.project_id = context.project_id
          and agent_threads.owner_id = p_user_id
        union all
        select 'audit:' || audit_events.id::text,
          audit_events.action,
          context.project_name,
          audit_events.created_at
        from public.audit_events
        where audit_events.target_type = 'project'
          and audit_events.target_id = context.project_id
        order by created_at desc
        limit 10
      ) as activity
    ), '[]'::jsonb)
  ) into result;

  return result;
end;
$$;

revoke all on function public.ensure_user_project_context(uuid) from public, anon, authenticated;
revoke all on function public.activate_project(uuid, uuid) from public, anon, authenticated;
revoke all on function public.create_workspace_with_project(uuid, text, text) from public, anon, authenticated;
revoke all on function public.create_project(uuid, uuid, text) from public, anon, authenticated;
revoke all on function public.rename_project(uuid, uuid, text) from public, anon, authenticated;
revoke all on function public.archive_project(uuid, uuid) from public, anon, authenticated;
revoke all on function public.get_project_catalog(uuid) from public, anon, authenticated;

grant execute on function public.ensure_user_project_context(uuid) to service_role;
grant execute on function public.activate_project(uuid, uuid) to service_role;
grant execute on function public.create_workspace_with_project(uuid, text, text) to service_role;
grant execute on function public.create_project(uuid, uuid, text) to service_role;
grant execute on function public.rename_project(uuid, uuid, text) to service_role;
grant execute on function public.archive_project(uuid, uuid) to service_role;
grant execute on function public.get_project_catalog(uuid) to service_role;
