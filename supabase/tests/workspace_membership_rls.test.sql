begin;

create extension if not exists pgtap with schema extensions;
select plan(39);

select results_eq(
  $$select workspace_id from public.projects
    where id = '00000000-0000-0000-0000-000000000001'$$,
  array['00000000-0000-0000-0000-000000000001'::uuid],
  'existing projects are retained and assigned a workspace'
);

insert into auth.users (id, email) values
  ('10000000-0000-0000-0000-000000000001', 'owner@kusama.test'),
  ('10000000-0000-0000-0000-000000000002', 'editor@kusama.test'),
  ('10000000-0000-0000-0000-000000000003', 'viewer@kusama.test'),
  ('10000000-0000-0000-0000-000000000004', 'outsider@kusama.test'),
  ('10000000-0000-0000-0000-000000000005', 'provision@kusama.test');

set local role service_role;

select results_eq(
  $$select count(distinct project_id)
    from (
      select project_id from public.ensure_personal_project(
        '10000000-0000-0000-0000-000000000005'
      )
      union all
      select project_id from public.ensure_personal_project(
        '10000000-0000-0000-0000-000000000005'
      )
    ) as provisioned$$,
  array[1::bigint],
  'personal project provisioning is idempotent'
);

select results_eq(
  $$select count(*) from public.workspace_members
    where workspace_id = '10000000-0000-0000-0000-000000000005'
      and user_id = '10000000-0000-0000-0000-000000000005'
      and role = 'owner'$$,
  array[1::bigint],
  'personal project provisioning creates owner membership'
);

reset role;

insert into public.workspace_members (workspace_id, user_id, role)
values (
  '10000000-0000-0000-0000-000000000005',
  '10000000-0000-0000-0000-000000000004',
  'owner'
);

update public.workspace_members
set role = 'viewer'
where workspace_id = '10000000-0000-0000-0000-000000000005'
  and user_id = '10000000-0000-0000-0000-000000000005';

set local role service_role;

select results_eq(
  $$select role from public.ensure_personal_project(
    '10000000-0000-0000-0000-000000000005'
  )$$,
  array['viewer'::text],
  'provisioning reports the current membership role without escalating it'
);

reset role;

insert into public.workspaces (id, name) values
  ('20000000-0000-0000-0000-000000000001', 'Alpha workspace'),
  ('20000000-0000-0000-0000-000000000002', 'Beta workspace');

insert into public.workspace_members (workspace_id, user_id, role) values
  ('20000000-0000-0000-0000-000000000001', '10000000-0000-0000-0000-000000000001', 'owner'),
  ('20000000-0000-0000-0000-000000000001', '10000000-0000-0000-0000-000000000002', 'editor'),
  ('20000000-0000-0000-0000-000000000001', '10000000-0000-0000-0000-000000000003', 'viewer'),
  ('20000000-0000-0000-0000-000000000002', '10000000-0000-0000-0000-000000000002', 'editor'),
  ('20000000-0000-0000-0000-000000000002', '10000000-0000-0000-0000-000000000004', 'owner');

insert into public.projects (id, workspace_id, name) values
  ('30000000-0000-0000-0000-000000000001', '20000000-0000-0000-0000-000000000001', 'Alpha project'),
  ('30000000-0000-0000-0000-000000000002', '20000000-0000-0000-0000-000000000002', 'Beta project');

insert into public.datasets (id, project_id, name, slug) values
  ('40000000-0000-0000-0000-000000000001', '30000000-0000-0000-0000-000000000001', 'Alpha data', 'alpha-data'),
  ('40000000-0000-0000-0000-000000000002', '30000000-0000-0000-0000-000000000002', 'Beta data', 'beta-data');

insert into public.dataset_versions (
  id,
  dataset_id,
  version_number,
  status,
  source_filename,
  source_format,
  source_path,
  normalized_path,
  row_count,
  column_count,
  size_bytes,
  completeness,
  duplicate_percentage
) values
  (
    '50000000-0000-0000-0000-000000000001',
    '40000000-0000-0000-0000-000000000001',
    1,
    'ready',
    'alpha.csv',
    'csv',
    '20000000-0000-0000-0000-000000000001/alpha.csv',
    '20000000-0000-0000-0000-000000000001/alpha.parquet',
    1,
    1,
    10,
    100,
    0
  ),
  (
    '50000000-0000-0000-0000-000000000002',
    '40000000-0000-0000-0000-000000000002',
    1,
    'ready',
    'beta.csv',
    'csv',
    '20000000-0000-0000-0000-000000000002/beta.csv',
    '20000000-0000-0000-0000-000000000002/beta.parquet',
    1,
    1,
    10,
    100,
    0
  ),
  (
    '50000000-0000-0000-0000-000000000003',
    '40000000-0000-0000-0000-000000000001',
    2,
    'ready',
    'alpha-v2.csv',
    'csv',
    '20000000-0000-0000-0000-000000000001/alpha-v2.csv',
    '20000000-0000-0000-0000-000000000001/alpha-v2.parquet',
    1,
    1,
    10,
    100,
    0
  );

insert into public.agent_threads (id, dataset_version_id, owner_id) values
  ('60000000-0000-0000-0000-000000000001', '50000000-0000-0000-0000-000000000001', '10000000-0000-0000-0000-000000000003'),
  ('60000000-0000-0000-0000-000000000002', '50000000-0000-0000-0000-000000000002', '10000000-0000-0000-0000-000000000004'),
  ('60000000-0000-0000-0000-000000000003', '50000000-0000-0000-0000-000000000003', '10000000-0000-0000-0000-000000000001');

insert into public.dataset_versions (
  id, dataset_id, version_number, status, source_filename, source_format,
  source_path, normalized_path, row_count, column_count, size_bytes,
  completeness, duplicate_percentage, upload_status
) values (
  '50000000-0000-0000-0000-000000000004',
  '40000000-0000-0000-0000-000000000001',
  3, 'processing', 'new.csv', 'csv',
  '20000000-0000-0000-0000-000000000001/editor/new.csv',
  '20000000-0000-0000-0000-000000000001/editor/new.parquet',
  0, 0, 10, 0, 0, 'pending'
);

insert into public.dataset_columns (
  dataset_version_id,
  position,
  name,
  data_type,
  null_percentage,
  unique_count
) values
  ('50000000-0000-0000-0000-000000000001', 0, 'alpha', 'integer', 0, 1),
  ('50000000-0000-0000-0000-000000000002', 0, 'beta', 'integer', 0, 1);

insert into public.agent_messages (thread_id, role, content) values
  ('60000000-0000-0000-0000-000000000001', 'assistant', 'Alpha analysis'),
  ('60000000-0000-0000-0000-000000000002', 'assistant', 'Beta analysis'),
  ('60000000-0000-0000-0000-000000000003', 'assistant', 'Shared analysis');

insert into storage.objects (bucket_id, name) values
  ('datasets', '20000000-0000-0000-0000-000000000001/existing/source.csv'),
  ('datasets', '20000000-0000-0000-0000-000000000002/existing/source.csv');

set local role authenticated;
set local request.jwt.claim.sub = '10000000-0000-0000-0000-000000000003';

select throws_ok(
  $$select * from public.ensure_personal_project(
    '10000000-0000-0000-0000-000000000003'
  )$$,
  '42501',
  'permission denied for function ensure_personal_project',
  'authenticated users cannot call service provisioning directly'
);

select results_eq(
  $$select count(*) from public.projects$$,
  array[1::bigint],
  'viewer sees projects in their workspace'
);

select results_eq(
  $$select count(*) from public.datasets$$,
  array[1::bigint],
  'viewer sees datasets in their workspace'
);

select results_eq(
  $$select count(*) from public.dataset_versions$$,
  array[3::bigint],
  'viewer sees only dataset versions in their workspace'
);

select results_eq(
  $$select count(*) from public.dataset_columns$$,
  array[1::bigint],
  'viewer sees only dataset columns in their workspace'
);

select results_eq(
  $$select count(*) from storage.objects where bucket_id = 'datasets'$$,
  array[1::bigint],
  'viewer sees dataset objects in their workspace'
);

select throws_ok(
  $$insert into storage.objects (bucket_id, name)
    values (
      'datasets',
      '20000000-0000-0000-0000-000000000001/viewer/blocked.csv'
    )$$,
  '42501',
  'new row violates row-level security policy for table "objects"',
  'viewer cannot create dataset objects'
);

select results_eq(
  $$select count(*) from public.agent_messages$$,
  array[2::bigint],
  'viewer sees conversations created by workspace members'
);

select throws_ok(
  $$insert into public.agent_threads (dataset_version_id, owner_id)
    values (
      '50000000-0000-0000-0000-000000000003',
      '10000000-0000-0000-0000-000000000003'
    )$$,
  '42501',
  'new row violates row-level security policy for table "agent_threads"',
  'viewer cannot create agent threads'
);

select is_empty(
  $$update public.projects set name = 'Viewer edit' returning 1$$,
  'viewer cannot update projects'
);

select throws_ok(
  $$insert into public.datasets (project_id, name, slug)
    values ('30000000-0000-0000-0000-000000000001', 'Blocked', 'blocked')$$,
  '42501',
  'new row violates row-level security policy for table "datasets"',
  'viewer cannot create datasets'
);

set local request.jwt.claim.sub = '10000000-0000-0000-0000-000000000002';

select lives_ok(
  $$update public.projects
    set name = 'Editor update'
    where id = '30000000-0000-0000-0000-000000000001'$$,
  'editor can update projects'
);

select lives_ok(
  $$insert into public.datasets (project_id, name, slug)
    values ('30000000-0000-0000-0000-000000000001', 'Editor data', 'editor-data')$$,
  'editor can create datasets'
);

select throws_ok(
  $$delete from public.projects
    where id = '30000000-0000-0000-0000-000000000001'$$,
  '42501',
  'permission denied for table projects',
  'authenticated project hard deletes are disabled'
);

select throws_ok(
  $$update public.datasets
    set project_id = '30000000-0000-0000-0000-000000000002'
    where id = '40000000-0000-0000-0000-000000000001'$$,
  '23514',
  'Dataset resources cannot change parents or storage paths',
  'datasets cannot move between projects'
);

select throws_ok(
  $$update public.dataset_versions
    set dataset_id = '40000000-0000-0000-0000-000000000002'
    where id = '50000000-0000-0000-0000-000000000001'$$,
  '23514',
  'Dataset resources cannot change parents or storage paths',
  'dataset versions cannot move between datasets'
);

select throws_ok(
  $$update public.dataset_columns
    set dataset_version_id = '50000000-0000-0000-0000-000000000002'
    where dataset_version_id = '50000000-0000-0000-0000-000000000001'$$,
  '23514',
  'Dataset resources cannot change parents or storage paths',
  'dataset columns cannot move between versions'
);

select throws_ok(
  $$insert into public.workspace_members (workspace_id, user_id, role)
    values (
      '20000000-0000-0000-0000-000000000001',
      '10000000-0000-0000-0000-000000000004',
      'viewer'
    )$$,
  '42501',
  'new row violates row-level security policy for table "workspace_members"',
  'editor cannot manage membership'
);

select lives_ok(
  $$insert into storage.objects (bucket_id, name)
    values ('datasets', '20000000-0000-0000-0000-000000000001/editor/new.csv')$$,
  'editor can create a pending dataset source object'
);

select throws_ok(
  $$insert into storage.objects (bucket_id, name)
    values ('datasets', '20000000-0000-0000-0000-000000000001/editor/arbitrary.csv')$$,
  '42501',
  'new row violates row-level security policy for table "objects"',
  'editor cannot create objects outside a pending upload intent'
);

select lives_ok(
  $$insert into public.agent_threads (dataset_version_id, owner_id)
    values (
      '50000000-0000-0000-0000-000000000001',
      '10000000-0000-0000-0000-000000000002'
    )$$,
  'editor can create their own agent thread'
);

select throws_ok(
  $$update public.agent_threads
    set model_messages = '[{"kind":"tampered"}]'::jsonb
    where id = '60000000-0000-0000-0000-000000000003'$$,
  '42501',
  'permission denied for table agent_threads',
  'editors cannot mutate conversation execution state directly'
);

set local request.jwt.claim.sub = '10000000-0000-0000-0000-000000000004';

select results_eq(
  $$select count(*) from public.projects
    where id = '30000000-0000-0000-0000-000000000001'$$,
  array[0::bigint],
  'outsider cannot read another workspace project'
);

select results_eq(
  $$select count(*) from public.workspace_members
    where workspace_id = '20000000-0000-0000-0000-000000000001'$$,
  array[0::bigint],
  'outsider cannot read another workspace membership'
);

select results_eq(
  $$select count(*) from public.dataset_versions
    where dataset_id = '40000000-0000-0000-0000-000000000001'$$,
  array[0::bigint],
  'outsider cannot read another workspace dataset versions'
);

select results_eq(
  $$select count(*) from public.dataset_columns
    where dataset_version_id = '50000000-0000-0000-0000-000000000001'$$,
  array[0::bigint],
  'outsider cannot read another workspace dataset columns'
);

select results_eq(
  $$select count(*) from public.agent_messages
    where thread_id in (
      '60000000-0000-0000-0000-000000000001',
      '60000000-0000-0000-0000-000000000003'
    )$$,
  array[0::bigint],
  'outsider cannot read another workspace conversations'
);

select throws_ok(
  $$insert into storage.objects (bucket_id, name)
    values ('datasets', '20000000-0000-0000-0000-000000000001/outsider/new.csv')$$,
  '42501',
  'new row violates row-level security policy for table "objects"',
  'outsider cannot create objects in another workspace'
);

select throws_ok(
  $$insert into public.datasets (project_id, name, slug)
    values ('30000000-0000-0000-0000-000000000001', 'Outside data', 'outside-data')$$,
  '42501',
  'new row violates row-level security policy for table "datasets"',
  'outsider cannot create datasets in another workspace'
);

select throws_ok(
  $$insert into public.agent_threads (dataset_version_id, owner_id)
    values (
      '50000000-0000-0000-0000-000000000001',
      '10000000-0000-0000-0000-000000000004'
    )$$,
  '42501',
  'new row violates row-level security policy for table "agent_threads"',
  'outsider cannot create conversations in another workspace'
);

set local request.jwt.claim.sub = '10000000-0000-0000-0000-000000000001';

select throws_ok(
  $$update public.workspace_members
    set role = 'viewer'
    where workspace_id = '20000000-0000-0000-0000-000000000001'
      and user_id = '10000000-0000-0000-0000-000000000001'$$,
  '23514',
  'A workspace must retain at least one owner',
  'the final owner cannot be demoted'
);

select throws_ok(
  $$delete from public.workspace_members
    where workspace_id = '20000000-0000-0000-0000-000000000001'
      and user_id = '10000000-0000-0000-0000-000000000001'$$,
  '23514',
  'A workspace must retain at least one owner',
  'the final owner cannot be removed'
);

select lives_ok(
  $$insert into public.workspace_members (workspace_id, user_id, role)
    values (
      '20000000-0000-0000-0000-000000000001',
      '10000000-0000-0000-0000-000000000004',
      'viewer'
    )$$,
  'owner can manage membership'
);

select results_eq(
  $$select count(*) from public.audit_events
    where workspace_id = '20000000-0000-0000-0000-000000000001'
      and action = 'workspace_member.created'
      and actor_id = '10000000-0000-0000-0000-000000000001'$$,
  array[1::bigint],
  'membership changes are audited'
);

select results_eq(
  $$select count(*) from public.audit_events
    where workspace_id = '20000000-0000-0000-0000-000000000001'
      and action = 'project.updated'
      and actor_id = '10000000-0000-0000-0000-000000000002'$$,
  array[1::bigint],
  'project changes are audited'
);

select * from finish();
rollback;
