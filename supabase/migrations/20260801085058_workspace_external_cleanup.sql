-- Workspace-owned Redis run logs are deleted by the trusted API before the
-- transactional database and Storage cleanup begins.

create or replace function public.list_workspace_run_ids(
  p_workspace_id uuid,
  p_user_id uuid
)
returns table(run_id uuid)
language plpgsql
security definer
set search_path = ''
as $$
begin
  if not exists (
    select 1
    from public.workspace_members
    where workspace_id = p_workspace_id
      and user_id = p_user_id
      and role = 'owner'
  ) then
    raise exception 'Workspace owner access is required' using errcode = '42501';
  end if;

  if not exists (
    select 1 from public.workspaces where id = p_workspace_id
  ) then
    raise exception 'Workspace not found' using errcode = 'P0002';
  end if;

  return query
  select runs.id
  from public.runs
  join public.projects on projects.id = runs.project_id
  where projects.workspace_id = p_workspace_id
  order by runs.id;
end;
$$;

revoke all on function public.list_workspace_run_ids(uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.list_workspace_run_ids(uuid, uuid)
  to service_role;
