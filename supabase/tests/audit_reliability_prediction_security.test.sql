begin;

create extension if not exists pgtap with schema extensions;
select plan(8);

insert into auth.users (id, email) values
  ('1c000000-0000-0000-0000-000000000001', 'audit-owner@kusama.test');
insert into public.workspaces (id, name) values
  ('2c000000-0000-0000-0000-000000000001', 'Audit workspace');
insert into public.workspace_members (workspace_id, user_id, role) values
  ('2c000000-0000-0000-0000-000000000001',
   '1c000000-0000-0000-0000-000000000001', 'owner');
insert into public.projects (id, workspace_id, name) values
  ('3c000000-0000-0000-0000-000000000001',
   '2c000000-0000-0000-0000-000000000001', 'Audit project'),
  ('3c000000-0000-0000-0000-000000000002',
   '2c000000-0000-0000-0000-000000000001', 'Other project');
insert into public.datasets (id, project_id, name, slug) values
  ('4c000000-0000-0000-0000-000000000001',
   '3c000000-0000-0000-0000-000000000001', 'Audit data', 'audit-data');
insert into public.dataset_versions (
  id, dataset_id, version_number, status, source_filename, source_format,
  source_path, normalized_path, row_count, column_count, size_bytes,
  completeness, duplicate_percentage, created_by
) values (
  '5c000000-0000-0000-0000-000000000001',
  '4c000000-0000-0000-0000-000000000001', 1, 'ready', 'audit.csv',
  'csv', 'audit/source.csv', 'audit/normalized.parquet', 2, 2, 100,
  100, 0, '1c000000-0000-0000-0000-000000000001'
);
insert into public.runs (
  id, project_id, actor_id, command_type, command_payload,
  idempotency_key, status
) values (
  '6c000000-0000-0000-0000-000000000001',
  '3c000000-0000-0000-0000-000000000001',
  '1c000000-0000-0000-0000-000000000001',
  'training.start', '{}'::jsonb, repeat('a', 20), 'running'
), (
  '6c000000-0000-0000-0000-000000000002',
  '3c000000-0000-0000-0000-000000000001',
  null,
  'prediction.batch', '{}'::jsonb, repeat('b', 20), 'waiting_approval'
);
insert into public.experiments (
  id, project_id, dataset_version_id, run_id, name, task, target_column,
  config, primary_metric, status, created_by
) values (
  '7c000000-0000-0000-0000-000000000001',
  '3c000000-0000-0000-0000-000000000001',
  '5c000000-0000-0000-0000-000000000001',
  '6c000000-0000-0000-0000-000000000001',
  'Audit experiment', 'binary_classification', 'label',
  '{}'::jsonb, 'accuracy', 'succeeded',
  '1c000000-0000-0000-0000-000000000001'
);
insert into public.artifacts (
  id, project_id, run_id, kind, storage_path, checksum_sha256,
  media_type, size_bytes
) values (
  '8c000000-0000-0000-0000-000000000001',
  '3c000000-0000-0000-0000-000000000001',
  '6c000000-0000-0000-0000-000000000001',
  'model', 'audit/model.tar.gz', repeat('c', 64), 'application/gzip', 100
);
insert into public.experiment_candidates (
  id, experiment_id, rank, algorithm, metrics, model_artifact_id
) values (
  '9c000000-0000-0000-0000-000000000001',
  '7c000000-0000-0000-0000-000000000001', 1, 'ModelA',
  '{"predictor_model":"ModelA"}'::jsonb,
  '8c000000-0000-0000-0000-000000000001'
);
insert into public.model_versions (
  id, project_id, experiment_id, candidate_id, name, version, task,
  input_schema, output_schema, model_artifact_id, checksum_sha256, created_by
) values (
  'ac000000-0000-0000-0000-000000000001',
  '3c000000-0000-0000-0000-000000000001',
  '7c000000-0000-0000-0000-000000000001',
  '9c000000-0000-0000-0000-000000000001',
  'Audit model', 1, 'binary_classification',
  '{"type":"object"}'::jsonb, '{"type":"object"}'::jsonb,
  '8c000000-0000-0000-0000-000000000001', repeat('c', 64),
  '1c000000-0000-0000-0000-000000000001'
);
insert into public.deployments (
  id, project_id, name, active_model_version_id, status
) values (
  'bc000000-0000-0000-0000-000000000001',
  '3c000000-0000-0000-0000-000000000001',
  'production', 'ac000000-0000-0000-0000-000000000001', 'active'
), (
  'bc000000-0000-0000-0000-000000000002',
  '3c000000-0000-0000-0000-000000000002',
  'other', 'ac000000-0000-0000-0000-000000000001', 'active'
);

set local role service_role;

select throws_ok(
  $$insert into public.batch_predictions (run_id, deployment_id, input_version_id)
    values (
      '6c000000-0000-0000-0000-000000000002',
      'bc000000-0000-0000-0000-000000000002',
      '5c000000-0000-0000-0000-000000000001'
    )$$,
  '22023',
  'Deployment is not available for this project',
  'batch predictions reject deployments from another project'
);

insert into public.prediction_api_keys (
  id, project_id, deployment_id, name, key_prefix, key_hash,
  rate_limit_per_minute, created_by
) values (
  'cc000000-0000-0000-0000-000000000001',
  '3c000000-0000-0000-0000-000000000001',
  'bc000000-0000-0000-0000-000000000001',
  'Audit key', 'ksm_audit', repeat('d', 64), 1,
  '1c000000-0000-0000-0000-000000000001'
);

create temporary table prediction_reservation as
select (public.reserve_prediction_request(
  'cc000000-0000-0000-0000-000000000001'
) ->> 'event_id')::bigint as id;

select ok((select id > 0 from prediction_reservation),
  'a valid credential atomically reserves prediction capacity');
select is(
  (select prediction_api_key_id from public.prediction_events
   where id = (select id from prediction_reservation)),
  'cc000000-0000-0000-0000-000000000001'::uuid,
  'prediction events retain their credential identity'
);
select is(
  (select status from public.prediction_events
   where id = (select id from prediction_reservation)),
  'failed',
  'reservations fail closed until inference records success'
);
select ok(public.claim_prediction_request(
  (select id from prediction_reservation)
), 'the gateway atomically claims a live reservation before compute');
select ok(
  (select (aggregate ->> 'reserved_until')::timestamptz
      > now() + interval '14 minutes'
   from public.prediction_events
   where id = (select id from prediction_reservation)),
  'claimed prediction reservations outlive the maximum gateway wait'
);
select throws_ok(
  $$select public.reserve_prediction_request(
    'cc000000-0000-0000-0000-000000000001'
  )$$,
  'P0001',
  'Prediction rate limit exceeded',
  'rate limits apply atomically per credential'
);
select is(
  (select count(*) from public.prediction_events
   where prediction_api_key_id =
     'cc000000-0000-0000-0000-000000000001'),
  1::bigint,
  'rejected reservations do not create extra events'
);

select * from finish();
rollback;
