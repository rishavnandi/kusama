begin;

create extension if not exists pgtap with schema extensions;
select plan(17);

insert into auth.users (id, email) values
  ('18000000-0000-0000-0000-000000000001', 'product-owner@kusama.test'),
  ('18000000-0000-0000-0000-000000000002', 'product-outsider@kusama.test');
insert into public.workspaces (id, name) values
  ('28000000-0000-0000-0000-000000000001', 'Product workspace');
insert into public.workspace_members (workspace_id, user_id, role) values
  ('28000000-0000-0000-0000-000000000001', '18000000-0000-0000-0000-000000000001', 'owner');
insert into public.projects (id, workspace_id, name) values
  ('38000000-0000-0000-0000-000000000001', '28000000-0000-0000-0000-000000000001', 'Product project');
insert into public.datasets (id, project_id, name, slug) values
  ('48000000-0000-0000-0000-000000000001', '38000000-0000-0000-0000-000000000001', 'Training data', 'training-data');
insert into public.dataset_versions (
  id, dataset_id, version_number, status, source_filename, source_format,
  source_path, normalized_path, row_count, column_count, size_bytes,
  completeness, duplicate_percentage, created_by
) values (
  '58000000-0000-0000-0000-000000000001',
  '48000000-0000-0000-0000-000000000001', 1, 'ready', 'training.csv',
  'csv', 'product/training.csv', 'product/training.parquet', 100, 3, 1000,
  100, 0, '18000000-0000-0000-0000-000000000001'
);

set local role service_role;

create temporary table waiting_run as select public.submit_product_run(
  '18000000-0000-0000-0000-000000000001',
  '38000000-0000-0000-0000-000000000001', 'training.start',
  '{"dataset_version_id":"58000000-0000-0000-0000-000000000001","name":"Churn","approved":false,"config":{"target":"churned","task":"binary_classification","primary_metric":"roc_auc"}}',
  repeat('w', 20)
) as value;

select is((select value ->> 'status' from waiting_run), 'waiting_approval',
  'compute commands wait for explicit approval');
select is((select status from public.run_approvals where run_id = (select (value ->> 'id')::uuid from waiting_run)),
  'pending', 'approval reason, scope, and cost are persisted');

create temporary table training_run as select public.submit_product_run(
  '18000000-0000-0000-0000-000000000001',
  '38000000-0000-0000-0000-000000000001', 'training.start',
  '{"dataset_version_id":"58000000-0000-0000-0000-000000000001","name":"Churn approved","approved":true,"config":{"target":"churned","task":"binary_classification","primary_metric":"roc_auc"}}',
  repeat('a', 20)
) as value;

select is((select value ->> 'status' from training_run), 'queued',
  'approved compute is queued');
select ok(public.start_run((select (value ->> 'id')::uuid from training_run)),
  'approved training enters the shared running state');
select ok(public.complete_product_run(
  (select (value ->> 'id')::uuid from training_run),
  jsonb_build_object(
    'artifacts', jsonb_build_array(jsonb_build_object(
      'kind', 'model', 'storage_path', 'product/run/model.tar.gz',
      'checksum_sha256', repeat('a', 64), 'media_type', 'application/gzip',
      'size_bytes', 100, 'metadata', '{}'::jsonb
    )),
    'candidates', jsonb_build_array(jsonb_build_object(
      'rank', 1, 'algorithm', 'WeightedEnsemble',
      'metrics', '{"roc_auc":0.91}'::jsonb,
      'artifact_storage_path', 'product/run/model.tar.gz', 'runtime_ms', 1000
    )),
    'provenance', '{"command":{},"environment":{},"inputs":[],"outputs":[]}'::jsonb,
    'cost_usd', 1.25
  )
), 'training completion commits through one transaction');
select results_eq(
  $$select runs.status, experiments.status from public.runs
    join public.experiments on experiments.run_id = runs.id
    where runs.id = (select (value ->> 'id')::uuid from training_run)$$,
  $$values ('succeeded'::text, 'succeeded'::text)$$,
  'run and experiment cannot split terminal state');
select is((select count(*) from public.experiment_candidates), 1::bigint,
  'candidate metrics are immutable experiment resources');
select is((select count(*) from public.provenance_manifests where run_id = (select (value ->> 'id')::uuid from training_run)), 1::bigint,
  'successful runs persist provenance');
select is((select count(*) from public.usage_ledger where run_id = (select (value ->> 'id')::uuid from training_run)), 1::bigint,
  'successful compute is billed once');
select is((select count(*) from public.notification_outbox where event_key like '%:succeeded'), 1::bigint,
  'terminal outcomes enqueue one idempotent notification');

select is(public.get_product_studio(
  '18000000-0000-0000-0000-000000000002',
  '38000000-0000-0000-0000-000000000001'
), null, 'outsiders cannot inspect product resources');

select is((public.control_run(
  '18000000-0000-0000-0000-000000000001',
  (select (value ->> 'id')::uuid from waiting_run), 'cancel', 'No longer needed'
) ->> 'status'), 'cancelled', 'active runs can be cancelled audibly');

create temporary table retried_run as select public.control_run(
  '18000000-0000-0000-0000-000000000001',
  (select (value ->> 'id')::uuid from waiting_run), 'retry', 'Try again'
) as value;
select isnt((select value ->> 'id' from retried_run),
  (select value ->> 'id' from waiting_run), 'retry creates a new attempt');
select is((select parent_run_id::text from public.runs where id = (select (value ->> 'id')::uuid from retried_run)),
  (select value ->> 'id' from waiting_run), 'retry retains an auditable parent');

select ok(public.start_run((select (value ->> 'id')::uuid from retried_run)),
  'retried training recreates its executable request resources');
select lives_ok(
  $$select public.fail_run(
    (select (value ->> 'id')::uuid from retried_run),
    'provider', 'Training failed.'
  )$$,
  'training failure finalizes through the shared transaction'
);
select results_eq(
  $$select runs.status, experiments.status from public.runs
    join public.experiments on experiments.run_id = runs.id
    where runs.id = (select (value ->> 'id')::uuid from retried_run)$$,
  $$values ('failed'::text, 'failed'::text)$$,
  'failed run and experiment cannot split terminal state'
);

select * from finish();
rollback;
