begin;

create extension if not exists pgtap with schema extensions;
select plan(5);

insert into auth.users (id, email) values
  ('1e000000-0000-0000-0000-000000000001', 'timeout@kusama.test');
insert into public.workspaces (id, name) values
  ('2e000000-0000-0000-0000-000000000001', 'Timeout workspace');
insert into public.workspace_members (workspace_id, user_id, role) values
  ('2e000000-0000-0000-0000-000000000001',
   '1e000000-0000-0000-0000-000000000001', 'owner');
insert into public.projects (id, workspace_id, name) values
  ('3e000000-0000-0000-0000-000000000001',
   '2e000000-0000-0000-0000-000000000001', 'Timeout project');
insert into public.datasets (id, project_id, name, slug) values
  ('4e000000-0000-0000-0000-000000000001',
   '3e000000-0000-0000-0000-000000000001', 'Timeout data', 'timeout-data');
insert into public.dataset_versions (
  id, dataset_id, version_number, status, source_filename, source_format,
  source_path, normalized_path, row_count, column_count, size_bytes,
  completeness, duplicate_percentage, ingestion_step, ingestion_progress,
  ingestion_started_at, created_by
) values
  ('5e000000-0000-0000-0000-000000000001',
   '4e000000-0000-0000-0000-000000000001', 1, 'ready', 'ready.csv', 'csv',
   'timeout/ready.csv', 'timeout/ready.parquet', 10, 2, 100, 100, 0,
   'complete', 100, now(), '1e000000-0000-0000-0000-000000000001'),
  ('5e000000-0000-0000-0000-000000000002',
   '4e000000-0000-0000-0000-000000000001', 2, 'processing',
   'processing.csv', 'csv', 'timeout/processing.csv',
   'timeout/processing.parquet', 0, 0, 100, 0, 0,
   'validating', 10, now(), '1e000000-0000-0000-0000-000000000001');

set local role service_role;

create temporary table isolated_run as select public.submit_product_run(
  '1e000000-0000-0000-0000-000000000001',
  '3e000000-0000-0000-0000-000000000001', 'training.start',
  '{"dataset_version_id":"5e000000-0000-0000-0000-000000000001","name":"Timeout model","approved":true,"config":{"target":"label","task":"binary_classification","primary_metric":"accuracy"}}',
  repeat('t', 20)
) as value;

select ok(public.start_run(
  (select (value ->> 'id')::uuid from isolated_run)
), 'isolated training enters the running state');

select ok(public.prepare_remote_execution(
  '6e000000-0000-0000-0000-000000000001', 'training.start', 3720,
  (select (value ->> 'id')::uuid from isolated_run), null
), 'isolated parent orchestration accepts the 3720-second maximum');

select throws_ok(
  $$select public.prepare_remote_execution(
    '6e000000-0000-0000-0000-000000000002', 'training.start', 3721,
    (select (value ->> 'id')::uuid from isolated_run), null
  )$$,
  '22023', 'Invalid remote execution request',
  'isolated parent orchestration rejects timeouts above 3720 seconds'
);

select ok(public.prepare_remote_execution(
  '6e000000-0000-0000-0000-000000000003', 'dataset.ingestion', 3600,
  null, '5e000000-0000-0000-0000-000000000002'
), 'non-isolated remote execution retains the 3600-second maximum');

select throws_ok(
  $$select public.prepare_remote_execution(
    '6e000000-0000-0000-0000-000000000004', 'dataset.ingestion', 3601,
    null, '5e000000-0000-0000-0000-000000000002'
  )$$,
  '22023', 'Invalid remote execution request',
  'non-isolated remote execution still rejects timeouts above one hour'
);

select * from finish();
rollback;
