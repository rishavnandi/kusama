begin;

create extension if not exists pgtap with schema extensions;
select plan(9);

insert into auth.users (id, email) values
  ('12000000-0000-0000-0000-000000000001', 'upload-owner@kusama.test'),
  ('12000000-0000-0000-0000-000000000002', 'upload-viewer@kusama.test');

insert into public.workspaces (id, name)
values ('22000000-0000-0000-0000-000000000001', 'Upload workspace');

insert into public.workspace_members (workspace_id, user_id, role) values
  (
    '22000000-0000-0000-0000-000000000001',
    '12000000-0000-0000-0000-000000000001',
    'owner'
  ),
  (
    '22000000-0000-0000-0000-000000000001',
    '12000000-0000-0000-0000-000000000002',
    'viewer'
  );

insert into public.projects (id, workspace_id, name) values (
  '32000000-0000-0000-0000-000000000001',
  '22000000-0000-0000-0000-000000000001',
  'Upload project'
);

set local role service_role;

create temporary table first_intent as
select * from public.create_dataset_upload_intent(
  '12000000-0000-0000-0000-000000000001',
  '22000000-0000-0000-0000-000000000001',
  '32000000-0000-0000-0000-000000000001',
  'Customer churn',
  'customers.csv',
  'csv',
  128,
  'scoped-upload-key-0000000000000001'
);

select results_eq(
  $$select status from first_intent$$,
  array['processing'::text],
  'editors receive a pending upload intent'
);

select results_eq(
  $$select upload_path like
    '22000000-0000-0000-0000-000000000001/%/original.csv'
    from first_intent$$,
  array[true],
  'upload paths are scoped to the authorized workspace'
);

select results_eq(
  $$select version_id from public.create_dataset_upload_intent(
    '12000000-0000-0000-0000-000000000001',
    '22000000-0000-0000-0000-000000000001',
    '32000000-0000-0000-0000-000000000001',
    'Customer churn',
    'customers.csv',
    'csv',
    128,
    'scoped-upload-key-0000000000000001'
  )$$,
  $$select version_id from first_intent$$,
  'repeated intents return the same dataset version'
);

select results_eq(
  $$select count(*) from public.datasets
    where project_id = '32000000-0000-0000-0000-000000000001'$$,
  array[1::bigint],
  'idempotent intent creation does not orphan parent datasets'
);

select throws_ok(
  $$select * from public.create_dataset_upload_intent(
    '12000000-0000-0000-0000-000000000001',
    '22000000-0000-0000-0000-000000000001',
    '32000000-0000-0000-0000-000000000001',
    'Customer churn',
    'customers.csv',
    'csv',
    256,
    'scoped-upload-key-0000000000000001'
  )$$,
  '22023',
  'Idempotency key does not match the original upload request',
  'idempotency keys cannot be reused with conflicting metadata'
);

update public.dataset_versions
set status = 'failed', upload_status = 'cancelled'
where id = (select version_id from first_intent);

select results_eq(
  $$select status from public.create_dataset_upload_intent(
    '12000000-0000-0000-0000-000000000001',
    '22000000-0000-0000-0000-000000000001',
    '32000000-0000-0000-0000-000000000001',
    'Customer churn',
    'customers.csv',
    'csv',
    128,
    'scoped-upload-key-0000000000000001'
  )$$,
  array['processing'::text],
  'a cancelled upload can retry the same version'
);

select results_eq(
  $$select upload_status from public.dataset_versions
    where id = (select version_id from first_intent)$$,
  array['pending'::text],
  'retrying resets the upload lifecycle without duplicating data'
);

select throws_ok(
  $$select * from public.create_dataset_upload_intent(
    '12000000-0000-0000-0000-000000000002',
    '22000000-0000-0000-0000-000000000001',
    '32000000-0000-0000-0000-000000000001',
    'Blocked',
    'blocked.csv',
    'csv',
    128,
    'scoped-upload-key-0000000000000002'
  )$$,
  '42501',
  'Workspace write access is required',
  'viewers cannot create upload intents'
);

set local role authenticated;
set local request.jwt.claim.sub = '12000000-0000-0000-0000-000000000001';

select throws_ok(
  $$select * from public.create_dataset_upload_intent(
    '12000000-0000-0000-0000-000000000001',
    '22000000-0000-0000-0000-000000000001',
    '32000000-0000-0000-0000-000000000001',
    'Blocked direct call',
    'blocked.csv',
    'csv',
    128,
    'scoped-upload-key-0000000000000003'
  )$$,
  '42501',
  'permission denied for function create_dataset_upload_intent',
  'authenticated clients cannot bypass the API upload workflow'
);

select * from finish();
rollback;
