create schema if not exists private;
revoke all on schema private from public;

create table public.workspaces (
  id uuid primary key default gen_random_uuid(),
  name text not null check (length(trim(name)) > 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table public.workspace_members (
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  role text not null check (role in ('owner', 'editor', 'viewer')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (workspace_id, user_id)
);

create index workspace_members_user_id_idx
  on public.workspace_members(user_id, workspace_id);

comment on constraint workspace_members_user_id_fkey
on public.workspace_members is
  'Sole owners must transfer ownership before account deletion; cascades may not orphan a workspace.';

alter table public.projects add column workspace_id uuid;

-- The empty bootstrap project predates authentication and remains service-only.
-- Any other ownerless project may contain user data and must be repaired explicitly.
do $$
begin
  if exists (
    select 1
    from public.projects
    where projects.owner_id is null
      and (
        projects.id <> '00000000-0000-0000-0000-000000000001'
        or exists (
          select 1 from public.datasets
          where datasets.project_id = projects.id
        )
      )
  ) then
    raise exception 'Cannot migrate a non-empty or non-bootstrap ownerless project'
      using errcode = '23514';
  end if;
end;
$$;

insert into public.workspaces (id, name)
select users.id, 'Personal workspace'
from auth.users as users
on conflict (id) do nothing;

insert into public.workspaces (id, name)
select coalesce(projects.owner_id, projects.id), 'Personal workspace'
from public.projects as projects
on conflict (id) do nothing;

insert into public.workspace_members (workspace_id, user_id, role)
select users.id, users.id, 'owner'
from auth.users as users
on conflict (workspace_id, user_id) do nothing;

update public.projects
set workspace_id = coalesce(owner_id, id);

insert into public.workspace_members (workspace_id, user_id, role)
select projects.workspace_id, projects.owner_id, 'owner'
from public.projects as projects
where projects.owner_id is not null
on conflict (workspace_id, user_id) do update set role = 'owner';

alter table public.projects
  alter column workspace_id set not null,
  add constraint projects_workspace_id_fkey
    foreign key (workspace_id) references public.workspaces(id) on delete restrict;

create index projects_workspace_id_idx on public.projects(workspace_id);

create table public.audit_events (
  id bigint generated always as identity primary key,
  workspace_id uuid not null references public.workspaces(id) on delete restrict,
  actor_id uuid references auth.users(id) on delete set null,
  action text not null,
  target_type text not null,
  target_id uuid not null,
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index audit_events_workspace_created_at_idx
  on public.audit_events(workspace_id, created_at desc);

insert into public.audit_events (
  workspace_id,
  actor_id,
  action,
  target_type,
  target_id,
  details
)
select
  projects.workspace_id,
  projects.owner_id,
  'project.migrated',
  'project',
  projects.id,
  jsonb_build_object('name', projects.name)
from public.projects as projects;

insert into public.audit_events (
  workspace_id,
  actor_id,
  action,
  target_type,
  target_id,
  details
)
select
  workspace_members.workspace_id,
  workspace_members.user_id,
  'workspace_member.migrated',
  'workspace_member',
  workspace_members.user_id,
  jsonb_build_object('role', workspace_members.role)
from public.workspace_members;

create or replace function private.workspace_role(p_workspace_id uuid)
returns text
language sql
stable
security definer
set search_path = ''
as $$
  select workspace_members.role
  from public.workspace_members
  where workspace_members.workspace_id = p_workspace_id
    and workspace_members.user_id = (select auth.uid());
$$;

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
    and workspace_members.user_id = (select auth.uid());
$$;

create or replace function private.storage_workspace_role(p_name text)
returns text
language sql
stable
security definer
set search_path = ''
as $$
  select private.workspace_role(
    case
      when split_part(p_name, '/', 1)
        ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
      then split_part(p_name, '/', 1)::uuid
    end
  );
$$;

revoke all on function private.workspace_role(uuid) from public;
revoke all on function private.project_role(uuid) from public;
revoke all on function private.dataset_role(uuid) from public;
revoke all on function private.dataset_version_role(uuid) from public;
revoke all on function private.agent_thread_role(uuid) from public;
revoke all on function private.storage_workspace_role(text) from public;
grant usage on schema private to authenticated;
grant execute on function private.workspace_role(uuid) to authenticated;
grant execute on function private.project_role(uuid) to authenticated;
grant execute on function private.dataset_role(uuid) to authenticated;
grant execute on function private.dataset_version_role(uuid) to authenticated;
grant execute on function private.agent_thread_role(uuid) to authenticated;
grant execute on function private.storage_workspace_role(text) to authenticated;

create or replace function private.audit_workspace_change()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  row_data jsonb := case when tg_op = 'DELETE' then to_jsonb(old) else to_jsonb(new) end;
  workspace uuid := (row_data ->> 'workspace_id')::uuid;
  target uuid;
  resource text;
begin
  if tg_table_name = 'workspace_members' then
    target := (row_data ->> 'user_id')::uuid;
    resource := 'workspace_member';
  else
    target := (row_data ->> 'id')::uuid;
    resource := 'project';
  end if;

  insert into public.audit_events (
    workspace_id,
    actor_id,
    action,
    target_type,
    target_id,
    details
  ) values (
    workspace,
    (select auth.uid()),
    resource || '.' || case tg_op
      when 'INSERT' then 'created'
      when 'UPDATE' then 'updated'
      else 'deleted'
    end,
    resource,
    target,
    jsonb_build_object(
      'old', case when tg_op in ('UPDATE', 'DELETE') then to_jsonb(old) end,
      'new', case when tg_op in ('INSERT', 'UPDATE') then to_jsonb(new) end
    )
  );

  return case when tg_op = 'DELETE' then old else new end;
end;
$$;

create or replace function private.protect_workspace_identity()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if tg_table_name = 'projects' then
    if new.workspace_id <> old.workspace_id then
      raise exception 'A project cannot move between workspaces' using errcode = '23514';
    end if;
  elsif tg_table_name = 'workspace_members' then
    if new.workspace_id <> old.workspace_id or new.user_id <> old.user_id then
      raise exception 'A workspace membership identity is immutable' using errcode = '23514';
    end if;
  end if;
  return new;
end;
$$;

create or replace function private.set_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at = pg_catalog.now();
  return new;
end;
$$;

create or replace function private.protect_agent_thread_identity()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if new.dataset_version_id <> old.dataset_version_id
    or new.owner_id <> old.owner_id then
    raise exception 'An agent thread cannot change dataset or creator'
      using errcode = '23514';
  end if;
  return new;
end;
$$;

create or replace function private.protect_dataset_identity()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if tg_table_name = 'datasets' then
    if new.project_id <> old.project_id then
      raise exception 'Dataset resources cannot change parents or storage paths'
        using errcode = '23514';
    end if;
  elsif tg_table_name = 'dataset_versions' then
    if new.dataset_id <> old.dataset_id
      or new.source_path <> old.source_path
      or new.normalized_path <> old.normalized_path then
      raise exception 'Dataset resources cannot change parents or storage paths'
        using errcode = '23514';
    end if;
  elsif tg_table_name = 'dataset_columns' then
    if new.dataset_version_id <> old.dataset_version_id then
      raise exception 'Dataset resources cannot change parents or storage paths'
        using errcode = '23514';
    end if;
  end if;
  return new;
end;
$$;

create or replace function private.preserve_workspace_owner()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if old.role <> 'owner'
    or (tg_op = 'UPDATE' and new.role = 'owner') then
    return case when tg_op = 'DELETE' then old else new end;
  end if;

  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(old.workspace_id::text, 1)
  );

  if not exists (
    select 1
    from public.workspace_members
    where workspace_members.workspace_id = old.workspace_id
      and workspace_members.user_id <> old.user_id
      and workspace_members.role = 'owner'
  ) then
    raise exception 'A workspace must retain at least one owner'
      using errcode = '23514';
  end if;

  return case when tg_op = 'DELETE' then old else new end;
end;
$$;

create trigger projects_preserve_workspace
before update on public.projects
for each row execute function private.protect_workspace_identity();

create trigger workspace_members_preserve_identity
before update on public.workspace_members
for each row execute function private.protect_workspace_identity();

create trigger workspace_members_preserve_owner
before update or delete on public.workspace_members
for each row execute function private.preserve_workspace_owner();

create trigger agent_threads_preserve_identity
before update on public.agent_threads
for each row execute function private.protect_agent_thread_identity();

create trigger datasets_preserve_parent
before update on public.datasets
for each row execute function private.protect_dataset_identity();

create trigger dataset_versions_preserve_parent_and_paths
before update on public.dataset_versions
for each row execute function private.protect_dataset_identity();

create trigger dataset_columns_preserve_parent
before update on public.dataset_columns
for each row execute function private.protect_dataset_identity();

create trigger projects_audit_changes
after insert or update or delete on public.projects
for each row execute function private.audit_workspace_change();

create trigger workspace_members_audit_changes
after insert or update or delete on public.workspace_members
for each row execute function private.audit_workspace_change();

create trigger workspaces_set_updated_at
before update on public.workspaces
for each row execute function private.set_updated_at();

create trigger workspace_members_set_updated_at
before update on public.workspace_members
for each row execute function private.set_updated_at();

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

revoke all on function public.ensure_personal_project(uuid) from public;
revoke all on function public.ensure_personal_project(uuid) from anon;
revoke all on function public.ensure_personal_project(uuid) from authenticated;
grant execute on function public.ensure_personal_project(uuid) to service_role;

drop policy if exists "Users can read their project" on public.projects;
drop policy if exists "Users can create their project" on public.projects;
drop policy if exists "Users can update their project" on public.projects;
drop policy if exists "Users can delete their project" on public.projects;
drop policy if exists "Users can read their datasets" on public.datasets;
drop policy if exists "Users can create their datasets" on public.datasets;
drop policy if exists "Users can read their dataset versions" on public.dataset_versions;
drop policy if exists "Users can create their dataset versions" on public.dataset_versions;
drop policy if exists "Users can read their dataset columns" on public.dataset_columns;
drop policy if exists "Users can create their dataset columns" on public.dataset_columns;
drop policy if exists "Users can read their dataset files" on storage.objects;
drop policy if exists "Users can create their dataset files" on storage.objects;
drop policy if exists "Users can read their agent threads" on public.agent_threads;
drop policy if exists "Users can create their agent threads" on public.agent_threads;
drop policy if exists "Users can update their agent threads" on public.agent_threads;
drop policy if exists "Users can delete their agent threads" on public.agent_threads;
drop policy if exists "Users can read their agent messages" on public.agent_messages;
drop policy if exists "Users can create their agent messages" on public.agent_messages;

alter table public.workspaces enable row level security;
alter table public.workspace_members enable row level security;
alter table public.audit_events enable row level security;

create policy "Members can read workspaces"
on public.workspaces for select to authenticated
using ((select private.workspace_role(id)) is not null);

create policy "Owners can update workspaces"
on public.workspaces for update to authenticated
using ((select private.workspace_role(id)) = 'owner')
with check ((select private.workspace_role(id)) = 'owner');

create policy "Members can read workspace membership"
on public.workspace_members for select to authenticated
using ((select private.workspace_role(workspace_id)) is not null);

create policy "Owners can create workspace membership"
on public.workspace_members for insert to authenticated
with check ((select private.workspace_role(workspace_id)) = 'owner');

create policy "Owners can update workspace membership"
on public.workspace_members for update to authenticated
using ((select private.workspace_role(workspace_id)) = 'owner')
with check ((select private.workspace_role(workspace_id)) = 'owner');

create policy "Owners can delete workspace membership"
on public.workspace_members for delete to authenticated
using ((select private.workspace_role(workspace_id)) = 'owner');

create policy "Members can read projects"
on public.projects for select to authenticated
using ((select private.workspace_role(workspace_id)) is not null);

create policy "Editors can create projects"
on public.projects for insert to authenticated
with check ((select private.workspace_role(workspace_id)) in ('owner', 'editor'));

create policy "Editors can update projects"
on public.projects for update to authenticated
using ((select private.workspace_role(workspace_id)) in ('owner', 'editor'))
with check ((select private.workspace_role(workspace_id)) in ('owner', 'editor'));

create policy "Members can read datasets"
on public.datasets for select to authenticated
using ((select private.project_role(project_id)) is not null);

create policy "Editors can create datasets"
on public.datasets for insert to authenticated
with check ((select private.project_role(project_id)) in ('owner', 'editor'));

create policy "Editors can update datasets"
on public.datasets for update to authenticated
using ((select private.project_role(project_id)) in ('owner', 'editor'))
with check ((select private.project_role(project_id)) in ('owner', 'editor'));

create policy "Editors can delete datasets"
on public.datasets for delete to authenticated
using ((select private.project_role(project_id)) in ('owner', 'editor'));

create policy "Members can read dataset versions"
on public.dataset_versions for select to authenticated
using ((select private.dataset_role(dataset_id)) is not null);

create policy "Editors can create dataset versions"
on public.dataset_versions for insert to authenticated
with check ((select private.dataset_role(dataset_id)) in ('owner', 'editor'));

create policy "Editors can update dataset versions"
on public.dataset_versions for update to authenticated
using ((select private.dataset_role(dataset_id)) in ('owner', 'editor'))
with check ((select private.dataset_role(dataset_id)) in ('owner', 'editor'));

create policy "Editors can delete dataset versions"
on public.dataset_versions for delete to authenticated
using ((select private.dataset_role(dataset_id)) in ('owner', 'editor'));

create policy "Members can read dataset columns"
on public.dataset_columns for select to authenticated
using ((select private.dataset_version_role(dataset_version_id)) is not null);

create policy "Editors can create dataset columns"
on public.dataset_columns for insert to authenticated
with check (
  (select private.dataset_version_role(dataset_version_id)) in ('owner', 'editor')
);

create policy "Editors can update dataset columns"
on public.dataset_columns for update to authenticated
using (
  (select private.dataset_version_role(dataset_version_id)) in ('owner', 'editor')
)
with check (
  (select private.dataset_version_role(dataset_version_id)) in ('owner', 'editor')
);

create policy "Editors can delete dataset columns"
on public.dataset_columns for delete to authenticated
using (
  (select private.dataset_version_role(dataset_version_id)) in ('owner', 'editor')
);

create policy "Members can read their agent threads"
on public.agent_threads for select to authenticated
using ((select private.dataset_version_role(dataset_version_id)) is not null);

create policy "Editors can create their agent threads"
on public.agent_threads for insert to authenticated
with check (
  owner_id = (select auth.uid())
  and (select private.dataset_version_role(dataset_version_id)) in ('owner', 'editor')
);

create policy "Editors can delete their agent threads"
on public.agent_threads for delete to authenticated
using ((select private.dataset_version_role(dataset_version_id)) in ('owner', 'editor'));

create policy "Members can read their agent messages"
on public.agent_messages for select to authenticated
using ((select private.agent_thread_role(thread_id)) is not null);

create policy "Editors can create their agent messages"
on public.agent_messages for insert to authenticated
with check ((select private.agent_thread_role(thread_id)) in ('owner', 'editor'));

create policy "Members can read audit events"
on public.audit_events for select to authenticated
using ((select private.workspace_role(workspace_id)) is not null);

create policy "Members can read dataset files"
on storage.objects for select to authenticated
using (
  bucket_id = 'datasets'
  and (select private.storage_workspace_role(name)) is not null
);

create policy "Editors can create dataset files"
on storage.objects for insert to authenticated
with check (
  bucket_id = 'datasets'
  and (select private.storage_workspace_role(name)) in ('owner', 'editor')
);

create policy "Editors can update dataset files"
on storage.objects for update to authenticated
using (
  bucket_id = 'datasets'
  and (select private.storage_workspace_role(name)) in ('owner', 'editor')
)
with check (
  bucket_id = 'datasets'
  and (select private.storage_workspace_role(name)) in ('owner', 'editor')
);

create policy "Editors can delete dataset files"
on storage.objects for delete to authenticated
using (
  bucket_id = 'datasets'
  and (select private.storage_workspace_role(name)) in ('owner', 'editor')
);

grant select, update on table public.workspaces to authenticated;
grant select, insert, update, delete on table public.workspace_members to authenticated;
grant select, insert, update on table public.projects to authenticated;
revoke delete on table public.projects from authenticated;
comment on table public.projects is
  'Authenticated hard deletes are disabled; project lifecycle changes use trusted service workflows.';
grant select, insert, update, delete on table public.datasets to authenticated;
grant select, insert, update, delete on table public.dataset_versions to authenticated;
grant select, insert, update, delete on table public.dataset_columns to authenticated;
grant select, insert, delete on table public.agent_threads to authenticated;
grant select, insert on table public.agent_messages to authenticated;
grant select on table public.audit_events to authenticated;

grant all on table public.workspaces to service_role;
grant all on table public.workspace_members to service_role;
grant all on table public.audit_events to service_role;
grant usage, select on sequence public.audit_events_id_seq to service_role;

drop index if exists public.projects_owner_id_key;
alter table public.projects drop column owner_id;
