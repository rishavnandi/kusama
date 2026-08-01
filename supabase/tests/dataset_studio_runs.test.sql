begin;

create extension if not exists pgtap with schema extensions;
select plan(21);

insert into auth.users (id, email) values
  ('16000000-0000-0000-0000-000000000001', 'studio-owner@kusama.test'),
  ('16000000-0000-0000-0000-000000000002', 'studio-viewer@kusama.test'),
  ('16000000-0000-0000-0000-000000000003', 'studio-outsider@kusama.test'),
  ('16000000-0000-0000-0000-000000000004', 'studio-editor@kusama.test');
insert into public.workspaces (id, name) values
  ('26000000-0000-0000-0000-000000000001', 'Studio workspace');
insert into public.workspace_members (workspace_id, user_id, role) values
  ('26000000-0000-0000-0000-000000000001', '16000000-0000-0000-0000-000000000001', 'owner'),
  ('26000000-0000-0000-0000-000000000001', '16000000-0000-0000-0000-000000000002', 'viewer'),
  ('26000000-0000-0000-0000-000000000001', '16000000-0000-0000-0000-000000000004', 'editor');
insert into public.projects (id, workspace_id, name) values
  ('36000000-0000-0000-0000-000000000001', '26000000-0000-0000-0000-000000000001', 'Studio project');
insert into public.datasets (id, project_id, name, slug) values
  ('46000000-0000-0000-0000-000000000001', '36000000-0000-0000-0000-000000000001', 'Customers', 'customers');
insert into public.dataset_versions (
  id, dataset_id, version_number, status, source_filename, source_format,
  source_path, normalized_path, row_count, column_count, size_bytes,
  completeness, duplicate_percentage, created_by
) values (
  '56000000-0000-0000-0000-000000000001',
  '46000000-0000-0000-0000-000000000001', 1, 'ready', 'customers.csv',
  'csv', 'studio/customers.csv', 'studio/customers.parquet', 10, 2, 100,
  100, 0, '16000000-0000-0000-0000-000000000001'
);

set local role service_role;

select lives_ok(
  $$select public.claim_dataset_version_creator(
    '56000000-0000-0000-0000-000000000001',
    '16000000-0000-0000-0000-000000000001'
  )$$,
  'an authorized editor can claim upload authorship idempotently'
);

create temporary table version_intent as
select * from public.create_dataset_version_upload_intent(
  '16000000-0000-0000-0000-000000000001',
  '46000000-0000-0000-0000-000000000001',
  'Customers', 'customers-2.csv', 'csv', 120, repeat('v', 20)
);

select results_eq(
  $$select version_number, parent_version_id
    from public.dataset_versions join version_intent
      on version_intent.version_id = dataset_versions.id$$,
  $$values (2, '56000000-0000-0000-0000-000000000001'::uuid)$$,
  'new uploads create monotonic immutable versions with a parent'
);

select is(
  (select count(*) from public.create_dataset_version_upload_intent(
    '16000000-0000-0000-0000-000000000001',
    '46000000-0000-0000-0000-000000000001',
    'Customers', 'customers-2.csv', 'csv', 120, repeat('v', 20)
  )),
  1::bigint,
  'version upload intent is idempotent'
);

select is(
  (select count(*) from public.dataset_versions
   where dataset_id = '46000000-0000-0000-0000-000000000001'),
  2::bigint,
  'idempotent retry does not allocate another version'
);

select throws_ok(
  $$select public.create_dataset_version_upload_intent(
    '16000000-0000-0000-0000-000000000002',
    '46000000-0000-0000-0000-000000000001',
    'Customers', 'blocked.csv', 'csv', 120, repeat('x', 20)
  )$$,
  '42501', 'Workspace write access is required',
  'viewers cannot create dataset versions'
);

select throws_ok(
  $$select public.submit_run(
    '16000000-0000-0000-0000-000000000003',
    '36000000-0000-0000-0000-000000000001', 'training.start',
    '{"config":{}}'::jsonb, repeat('o', 20)
  )$$,
  '42501', 'Workspace write access is required',
  'users without project membership cannot submit commands'
);

create temporary table analysis_run as
select public.submit_run(
  '16000000-0000-0000-0000-000000000001',
  '36000000-0000-0000-0000-000000000001', 'analysis.sql',
  jsonb_build_object(
    'dataset_version_id', '56000000-0000-0000-0000-000000000001',
    'name', 'Customer count', 'sql', 'select count(*) from dataset'
  ), repeat('a', 20)
) as value;

select is(
  (select value ->> 'created' from analysis_run), 'true',
  'analysis command creates a durable run'
);

select lives_ok(
  $$select public.mark_run_dispatched(
    (select (value ->> 'id')::uuid from analysis_run)
  )$$,
  'queued command dispatch is durably recorded'
);

select is(
  public.submit_run(
    '16000000-0000-0000-0000-000000000001',
    '36000000-0000-0000-0000-000000000001', 'analysis.sql',
    jsonb_build_object(
      'dataset_version_id', '56000000-0000-0000-0000-000000000001',
      'name', 'Customer count', 'sql', 'select count(*) from dataset'
    ), repeat('a', 20)
  ) ->> 'created',
  'false', 'duplicate analysis command returns the existing run'
);

select is(
  public.submit_run(
    '16000000-0000-0000-0000-000000000004',
    '36000000-0000-0000-0000-000000000001', 'training.start',
    '{"config":{"target":"churned"}}'::jsonb, repeat('a', 20)
  ) ->> 'created',
  'true', 'idempotency keys are scoped to each actor'
);

select ok(
  public.start_run((select (value ->> 'id')::uuid from analysis_run)),
  'queued runs transition to running'
);

select ok(
  public.complete_analysis_run(
    (select (value ->> 'id')::uuid from analysis_run),
    '["count"]'::jsonb, '[[10]]'::jsonb, false
  ),
  'analysis results complete through the public run module'
);

select results_eq(
  $$select status, result_row_count
    from public.runs join public.analyses on analyses.run_id = runs.id
    where runs.id = (select (value ->> 'id')::uuid from analysis_run)$$,
  $$values ('succeeded'::text, 1)$$,
  'run and saved analysis commit together'
);

select is(
  jsonb_array_length(public.list_project_saved_analyses(
    '16000000-0000-0000-0000-000000000001',
    '36000000-0000-0000-0000-000000000001'
  )),
  1, 'saved analyses appear in the project catalog contract'
);

select is(
  (select count(*) from public.resource_lineage
   where upstream_id = '56000000-0000-0000-0000-000000000001'
     and downstream_type = 'analysis'),
  1::bigint,
  'completed analyses record dataset lineage'
);

-- The launch policy intentionally shares one free-account ingestion slot
-- across uploads and derived outputs. Close the earlier upload fixture before
-- exercising a transformation.
update public.dataset_versions
set status = 'failed', upload_status = 'cancelled'
where id = (select version_id from version_intent);

select throws_ok(
  $$select public.submit_run(
    '16000000-0000-0000-0000-000000000001',
    '36000000-0000-0000-0000-000000000001', 'dataset.transform',
    jsonb_build_object(
      'dataset_version_id', '56000000-0000-0000-0000-000000000001',
      'name', 'Unconfirmed', 'sql', 'select * from dataset',
      'confirmed', false
    ), repeat('t', 20)
  )$$,
  '22023', 'Dataset transformation requires confirmation',
  'transformations require explicit confirmation'
);

create temporary table transform_run as
select public.submit_run(
  '16000000-0000-0000-0000-000000000001',
  '36000000-0000-0000-0000-000000000001', 'dataset.transform',
  jsonb_build_object(
    'dataset_version_id', '56000000-0000-0000-0000-000000000001',
    'name', 'Filtered customers', 'sql', 'select * from dataset',
    'confirmed', true
  ), repeat('z', 20)
) as value;

select ok(
  public.start_run((select (value ->> 'id')::uuid from transform_run)),
  'confirmed transformation starts through the shared lifecycle'
);

create temporary table prepared_transform as
select public.prepare_transform_run(
  (select (value ->> 'id')::uuid from transform_run)
) as value;

select ok(
  public.finalize_transform_run(
    (select (value ->> 'id')::uuid from transform_run),
    '{"row_count":10,"column_count":1,"size_bytes":100,"completeness":100,"duplicate_percentage":0,"health_status":"healthy","distribution_path":"studio/transformed/distributions.json","distribution_status":"complete","columns":[{"name":"id","type":"BIGINT","null_percentage":0,"unique_count":10,"sample":1}]}'::jsonb,
    '[{"id":1}]'::jsonb
  ),
  'transform output and run finalize atomically'
);

select results_eq(
  $$select dataset_versions.status, runs.status,
      dataset_versions.ingestion_started_at is not null,
      dataset_versions.ingestion_completed_at is not null,
      dataset_versions.ingestion_runtime_ms is not null
    from public.runs
    join public.dataset_transform_requests
      on dataset_transform_requests.run_id = runs.id
    join public.dataset_versions
      on dataset_versions.id = dataset_transform_requests.output_version_id
    where runs.id = (select (value ->> 'id')::uuid from transform_run)$$,
  $$values ('ready'::text, 'succeeded'::text, true, true, true)$$,
  'atomic finalization leaves both resources terminal with ingestion timing'
);

set local role authenticated;
set local request.jwt.claim.sub = '16000000-0000-0000-0000-000000000001';

select throws_ok(
  $$update public.dataset_versions set row_count = 999
    where id = '56000000-0000-0000-0000-000000000001'$$,
  '42501', 'permission denied for table dataset_versions',
  'authenticated editors cannot rewrite immutable dataset versions'
);

select throws_ok(
  $$insert into public.dataset_columns (
    dataset_version_id, position, name, data_type, null_percentage, unique_count
  ) values (
    '56000000-0000-0000-0000-000000000001', 0, 'forged', 'TEXT', 0, 0
  )$$,
  '42501', 'permission denied for table dataset_columns',
  'authenticated editors cannot forge immutable schema metadata'
);

select * from finish();
rollback;
