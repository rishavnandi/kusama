begin;

create extension if not exists pgtap with schema extensions;
select plan(17);

insert into auth.users (id, email) values
  ('11000000-0000-0000-0000-000000000001', 'catalog-owner@kusama.test'),
  ('11000000-0000-0000-0000-000000000002', 'catalog-viewer@kusama.test'),
  ('11000000-0000-0000-0000-000000000003', 'catalog-outsider@kusama.test'),
  ('11000000-0000-0000-0000-000000000004', 'catalog-editor@kusama.test');

set local role service_role;

select results_eq(
  $$select project_name from public.ensure_user_project_context(
    '11000000-0000-0000-0000-000000000001'
  )$$,
  array['Personal project'::text],
  'first context access provisions a personal workspace and project'
);

select results_eq(
  $$select (public.get_project_catalog(
    '11000000-0000-0000-0000-000000000001'
  ) -> 'datasets')::text$$,
  array['[]'::text],
  'a new project catalog has a useful empty dataset collection'
);

insert into public.account_entitlements (user_id, plan, subscription_status)
values (
  '11000000-0000-0000-0000-000000000001',
  'pro',
  'active'
);

create temporary table created_workspace_project as
select public.create_workspace_with_project(
  '11000000-0000-0000-0000-000000000001',
  'Research workspace',
  'Forecasting'
) as project_id;

select results_eq(
  $$select workspaces.name
    from public.projects
    join public.workspaces on workspaces.id = projects.workspace_id
    join created_workspace_project on created_workspace_project.project_id = projects.id$$,
  array['Research workspace'::text],
  'users can create a workspace with an initial project'
);

select results_eq(
  $$select workspace_members.role
    from public.projects
    join public.workspace_members
      on workspace_members.workspace_id = projects.workspace_id
    join created_workspace_project on created_workspace_project.project_id = projects.id
    where workspace_members.user_id = '11000000-0000-0000-0000-000000000001'$$,
  array['owner'::text],
  'workspace creators become owners'
);

select results_eq(
  $$select active_project_id
    from public.user_project_preferences
    where user_id = '11000000-0000-0000-0000-000000000001'$$,
  $$select project_id from created_workspace_project$$,
  'new workspace projects become active'
);

insert into public.workspace_members (workspace_id, user_id, role)
select projects.workspace_id,
  '11000000-0000-0000-0000-000000000002',
  'viewer'
from public.projects
join created_workspace_project on created_workspace_project.project_id = projects.id;

insert into public.workspace_members (workspace_id, user_id, role)
select projects.workspace_id,
  '11000000-0000-0000-0000-000000000004',
  'editor'
from public.projects
join created_workspace_project on created_workspace_project.project_id = projects.id;

select throws_ok(
  $$select public.create_project(
    '11000000-0000-0000-0000-000000000002',
    projects.workspace_id,
    'Blocked project'
  )
  from public.projects
  join created_workspace_project on created_workspace_project.project_id = projects.id$$,
  '42501',
  'Workspace write access is required',
  'viewers cannot create projects'
);

create temporary table created_second_project as
select public.create_project(
  '11000000-0000-0000-0000-000000000001',
  projects.workspace_id,
  'Retention'
) as project_id
from public.projects
join created_workspace_project on created_workspace_project.project_id = projects.id;

insert into public.user_project_preferences (user_id, active_project_id)
select '11000000-0000-0000-0000-000000000004', project_id
from created_second_project;

select results_eq(
  $$select active_project_id from public.user_project_preferences
    where user_id = '11000000-0000-0000-0000-000000000001'$$,
  $$select project_id from created_second_project$$,
  'new projects become active'
);

select lives_ok(
  $$select public.rename_project(
    '11000000-0000-0000-0000-000000000004',
    project_id,
    'Customer retention'
  ) from created_second_project$$,
  'editors can rename active projects'
);

select results_eq(
  $$select name from public.projects
    join created_second_project on created_second_project.project_id = projects.id$$,
  array['Customer retention'::text],
  'project renames are persisted'
);

insert into public.datasets (project_id, name, slug)
select project_id, 'Archived data', 'archived-data'
from created_second_project;

select throws_ok(
  $$select public.activate_project(
    '11000000-0000-0000-0000-000000000003',
    project_id
  ) from created_second_project$$,
  'P0002',
  'Project not found',
  'outsiders cannot activate a project'
);

select lives_ok(
  $$select public.archive_project(
    '11000000-0000-0000-0000-000000000004',
    project_id
  ) from created_second_project$$,
  'editors can archive projects'
);

select results_eq(
  $$select active_project_id from public.user_project_preferences
    where user_id = '11000000-0000-0000-0000-000000000004'$$,
  $$select project_id from created_workspace_project$$,
  'archiving the active project selects an accessible fallback'
);

update public.user_project_preferences
set active_project_id = (select project_id from created_workspace_project)
where user_id = '11000000-0000-0000-0000-000000000001';

insert into public.datasets (id, project_id, name, slug)
select '11000000-0000-0000-0000-000000000010', project_id,
  'Catalog data', 'catalog-data'
from created_workspace_project;

insert into public.dataset_versions (
  id, dataset_id, version_number, status, source_filename, source_format,
  source_path, normalized_path, row_count, column_count, size_bytes,
  completeness, duplicate_percentage
) values (
  '11000000-0000-0000-0000-000000000011',
  '11000000-0000-0000-0000-000000000010',
  1, 'ready', 'catalog.csv', 'csv', 'catalog/source.csv',
  'catalog/normalized.parquet', 1, 1, 1, 100, 0
);

insert into public.agent_threads (dataset_version_id, owner_id, title) values
  (
    '11000000-0000-0000-0000-000000000011',
    '11000000-0000-0000-0000-000000000001',
    'Owner analysis'
  ),
  (
    '11000000-0000-0000-0000-000000000011',
    '11000000-0000-0000-0000-000000000002',
    'Viewer analysis'
  );

select results_eq(
  $$select analysis ->> 'title'
    from jsonb_array_elements(public.get_project_catalog(
      '11000000-0000-0000-0000-000000000001'
    ) -> 'analyses') as analysis$$,
  array['Owner analysis'::text],
  'catalog analyses are limited to the requesting users threads'
);

set local role authenticated;
set local request.jwt.claim.sub = '11000000-0000-0000-0000-000000000001';

select throws_ok(
  $$select * from public.get_project_catalog(
    '11000000-0000-0000-0000-000000000001'
  )$$,
  '42501',
  'permission denied for function get_project_catalog',
  'authenticated clients cannot bypass catalog authorization functions'
);

select results_eq(
  $$select count(*) from public.projects where archived_at is null$$,
  array[2::bigint],
  'project RLS exposes active projects across the users workspaces'
);

select results_eq(
  $$select count(*) from public.projects where archived_at is not null$$,
  array[1::bigint],
  'archived projects remain visible for lifecycle history'
);

select results_eq(
  $$select count(*) from public.datasets where name = 'Archived data'$$,
  array[0::bigint],
  'archived project resources leave authenticated product queries'
);

select * from finish();
rollback;
