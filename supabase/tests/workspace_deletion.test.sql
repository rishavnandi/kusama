begin;

create extension if not exists pgtap with schema extensions;
select plan(4);

insert into auth.users (id, email) values
  ('22000000-0000-0000-0000-000000000001', 'workspace-delete-regression@kusama.test');
insert into public.workspaces (id, name)
values ('22000000-0000-0000-0000-000000000002', 'Delete regression workspace');
insert into public.workspace_members (workspace_id, user_id, role)
values ('22000000-0000-0000-0000-000000000002', '22000000-0000-0000-0000-000000000001', 'owner');
insert into public.projects (id, workspace_id, name)
values ('22000000-0000-0000-0000-000000000003', '22000000-0000-0000-0000-000000000002', 'Delete regression project');
insert into public.user_project_preferences (user_id, active_project_id)
values ('22000000-0000-0000-0000-000000000001', '22000000-0000-0000-0000-000000000003');

set local role service_role;

select lives_ok(
  $$select public.delete_workspace(
    '22000000-0000-0000-0000-000000000002',
    '22000000-0000-0000-0000-000000000001'
  )$$,
  'workspace deletion succeeds with an active project preference'
);
select is((select count(*)::integer from public.workspaces
  where id = '22000000-0000-0000-0000-000000000002'), 0,
  'workspace is deleted');
select is((select count(*)::integer from public.projects
  where id = '22000000-0000-0000-0000-000000000003'), 0,
  'workspace project is deleted');
select is((select count(*)::integer from public.user_project_preferences
  where user_id = '22000000-0000-0000-0000-000000000001'), 0,
  'stale active preference is removed');

select * from finish();
rollback;
