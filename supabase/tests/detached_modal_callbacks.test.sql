begin;

create extension if not exists pgtap with schema extensions;
select plan(17);

insert into auth.users (id, email) values
  ('1d000000-0000-0000-0000-000000000001', 'remote@kusama.test');
insert into public.workspaces (id, name) values
  ('2d000000-0000-0000-0000-000000000001', 'Remote workspace');
insert into public.workspace_members (workspace_id, user_id, role) values
  ('2d000000-0000-0000-0000-000000000001',
   '1d000000-0000-0000-0000-000000000001', 'owner');
insert into public.projects (id, workspace_id, name) values
  ('3d000000-0000-0000-0000-000000000001',
   '2d000000-0000-0000-0000-000000000001', 'Remote project');
insert into public.datasets (id, project_id, name, slug) values
  ('4d000000-0000-0000-0000-000000000001',
   '3d000000-0000-0000-0000-000000000001', 'Remote data', 'remote-data');
insert into public.dataset_versions (
  id, dataset_id, version_number, status, source_filename, source_format,
  source_path, normalized_path, row_count, column_count, size_bytes,
  completeness, duplicate_percentage, ingestion_step, ingestion_progress,
  ingestion_started_at
) values
  ('5d000000-0000-0000-0000-000000000001',
   '4d000000-0000-0000-0000-000000000001', 1, 'processing', 'one.csv', 'csv',
   'remote/one.csv', 'remote/one.parquet', 0, 0, 100, 0, 0, 'validating', 10, now()),
  ('5d000000-0000-0000-0000-000000000002',
   '4d000000-0000-0000-0000-000000000001', 2, 'processing', 'two.csv', 'csv',
   'remote/two.csv', 'remote/two.parquet', 0, 0, 100, 0, 0, 'validating', 10, now()),
  ('5d000000-0000-0000-0000-000000000003',
   '4d000000-0000-0000-0000-000000000001', 3, 'processing', 'three.csv', 'csv',
   'remote/three.csv', 'remote/three.parquet', 0, 0, 100, 0, 0, 'validating', 10, now());

set local role service_role;

select ok(public.prepare_remote_execution(
  '6d000000-0000-0000-0000-000000000001', 'dataset.ingestion', 300,
  null, '5d000000-0000-0000-0000-000000000001'
), 'processing datasets can prepare a durable remote hand-off');
select ok(public.claim_remote_dispatch(
  '6d000000-0000-0000-0000-000000000001'
), 'one dispatcher atomically claims the provider spawn');
select ok(public.register_remote_execution(
  '6d000000-0000-0000-0000-000000000001', 'fc-test'
), 'the provider call id is registered before the worker is detached');
select ok(public.finish_remote_execution(
  '6d000000-0000-0000-0000-000000000001', 'succeeded',
  '{"profile":{"row_count":1,"column_count":1,"size_bytes":100,"completeness":100,"duplicate_percentage":0,"health_status":"healthy","distribution_status":"complete","columns":[{"name":"id","type":"BIGINT","null_percentage":0,"unique_count":1,"sample":1}]},"preview":[{"id":1}],"runtime_ms":10}',
  10, null
), 'Modal persists a bounded result without completing the resource directly');
select ok(public.consume_remote_execution(
  '6d000000-0000-0000-0000-000000000001'
), 'the Inngest callback atomically consumes the persisted result');
select is((select status from public.dataset_versions
  where id = '5d000000-0000-0000-0000-000000000001'), 'ready',
  'consumption finalizes the dataset');
select isnt((select consumed_at from public.remote_executions
  where completion_token = '6d000000-0000-0000-0000-000000000001'), null,
  'successful completion is marked consumed');

select ok(public.prepare_remote_execution(
  '6d000000-0000-0000-0000-000000000003', 'dataset.ingestion', 300,
  null, '5d000000-0000-0000-0000-000000000003'
), 'a fast worker can start before call registration');
select ok(public.claim_remote_dispatch(
  '6d000000-0000-0000-0000-000000000003'
), 'the fast worker has one dispatch owner');
select ok(public.finish_remote_execution(
  '6d000000-0000-0000-0000-000000000003', 'succeeded',
  '{"profile":{"row_count":0,"column_count":0,"size_bytes":0,"completeness":100,"duplicate_percentage":0,"health_status":"healthy","distribution_status":"complete","columns":[]},"preview":[],"runtime_ms":1}',
  1, null
) and public.consume_remote_execution(
  '6d000000-0000-0000-0000-000000000003'
), 'an early callback can finalize before registration');
select ok(public.register_remote_execution(
  '6d000000-0000-0000-0000-000000000003', 'fc-fast'
), 'late registration accepts an already-consumed successful callback');

select ok(public.prepare_remote_execution(
  '6d000000-0000-0000-0000-000000000002', 'dataset.ingestion', 1,
  null, '5d000000-0000-0000-0000-000000000002'
), 'a second execution can be prepared');
select public.claim_remote_dispatch(
  '6d000000-0000-0000-0000-000000000002'
);
reset role;
update public.remote_executions set expires_at = now() - interval '6 minutes'
  where completion_token = '6d000000-0000-0000-0000-000000000002';
set local role service_role;
select isnt(public.expire_remote_execution(
  '6d000000-0000-0000-0000-000000000002'
), null, 'timeout reconciliation claims overdue compute');
select is((select status from public.dataset_versions
  where id = '5d000000-0000-0000-0000-000000000002'), 'failed',
  'timeout reconciliation fails the still-processing dataset');
select isnt((select cancellation_requested_at from public.remote_executions
  where completion_token = '6d000000-0000-0000-0000-000000000002'), null,
  'timeout requests provider cancellation');
select is((select consumed_at from public.remote_executions
  where completion_token = '6d000000-0000-0000-0000-000000000002'), null,
  'timeout remains pending until provider cancellation is acknowledged');
select ok(public.acknowledge_remote_cancellation(
  '6d000000-0000-0000-0000-000000000002'
), 'a provider-less expired dispatch can be forgotten after the grace period');

select * from finish();
rollback;
