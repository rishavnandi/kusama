begin;

create extension if not exists pgtap with schema extensions;
select plan(11);

insert into auth.users (id, email)
values ('14000000-0000-0000-0000-000000000001', 'ingestion@kusama.test');

insert into public.workspaces (id, name)
values ('24000000-0000-0000-0000-000000000001', 'Ingestion workspace');

insert into public.workspace_members (workspace_id, user_id, role) values (
  '24000000-0000-0000-0000-000000000001',
  '14000000-0000-0000-0000-000000000001',
  'owner'
);

insert into public.projects (id, workspace_id, name) values (
  '34000000-0000-0000-0000-000000000001',
  '24000000-0000-0000-0000-000000000001',
  'Ingestion project'
);

insert into public.datasets (id, project_id, name, slug) values (
  '44000000-0000-0000-0000-000000000001',
  '34000000-0000-0000-0000-000000000001',
  'Ingestion dataset',
  'ingestion-dataset'
);

insert into public.dataset_versions (
  id, dataset_id, version_number, status, source_filename, source_format,
  source_path, normalized_path, row_count, column_count, size_bytes,
  completeness, duplicate_percentage, ingestion_step,
  ingestion_progress, ingestion_started_at, source_checksum
) values
  (
    '54000000-0000-0000-0000-000000000001',
    '44000000-0000-0000-0000-000000000001',
    1, 'processing', 'source.csv', 'csv', 'ingestion/source.csv',
    'ingestion/normalized.parquet', 0, 0, 10, 0, 0,
    'finalizing', 95, pg_catalog.now() - interval '1 second', repeat('a', 64)
  ),
  (
    '54000000-0000-0000-0000-000000000002',
    '44000000-0000-0000-0000-000000000001',
    2, 'processing', 'invalid.csv', 'csv', 'ingestion/invalid.csv',
    'ingestion/invalid.parquet', 0, 0, 10, 0, 0,
    'validating', 10, pg_catalog.now() - interval '1 second', null
  ),
  (
    '54000000-0000-0000-0000-000000000003',
    '44000000-0000-0000-0000-000000000001',
    3, 'processing', 'cancel.csv', 'csv', 'ingestion/cancel.csv',
    'ingestion/cancel.parquet', 0, 0, 10, 0, 0,
    'normalizing', 25, pg_catalog.now() - interval '1 second', repeat('b', 64)
  );

select ok(
  public.finalize_dataset_ingestion(
    '54000000-0000-0000-0000-000000000001',
    '{"row_count":1,"column_count":1,"size_bytes":100,"completeness":100,"duplicate_percentage":0,"health_status":"healthy","distribution_status":"complete","columns":[{"name":"id","type":"BIGINT","null_percentage":0,"unique_count":1,"sample":1}]}'::jsonb,
    '[{"id":1}]'::jsonb
  ),
  'finalization succeeds'
);

select results_eq(
  $$select status, ingestion_step, ingestion_progress
    from public.dataset_versions
    where id = '54000000-0000-0000-0000-000000000001'$$,
  $$values ('ready'::text, 'ready'::text, 100::smallint)$$,
  'finalization records ready progress'
);

select results_eq(
  $$select row_count, column_count, preview
    from public.dataset_versions
    where id = '54000000-0000-0000-0000-000000000001'$$,
  $$values (1::bigint, 1::integer, '[{"id":1}]'::jsonb)$$,
  'finalization records profile and bounded preview'
);

select is(
  (select count(*) from public.dataset_columns
   where dataset_version_id = '54000000-0000-0000-0000-000000000001'),
  1::bigint,
  'finalization records columns'
);

select ok(
  public.finalize_dataset_ingestion(
    '54000000-0000-0000-0000-000000000001',
    '{"row_count":1,"column_count":1,"size_bytes":100,"completeness":100,"duplicate_percentage":0,"columns":[]}'::jsonb,
    '[]'::jsonb
  ),
  'finalization is idempotent once ready'
);

select is(
  (select count(*) from public.dataset_columns
   where dataset_version_id = '54000000-0000-0000-0000-000000000001'),
  1::bigint,
  'idempotent finalization preserves committed columns'
);

select throws_ok(
  $$select public.finalize_dataset_ingestion(
    '54000000-0000-0000-0000-000000000002',
    '{"row_count":0,"column_count":0,"size_bytes":0,"completeness":100,"duplicate_percentage":0,"columns":[]}'::jsonb,
    '[]'::jsonb
  )$$,
  '22023', 'Invalid dataset ingestion result',
  'finalization rejects missing health and distribution metadata'
);

select public.fail_dataset_ingestion(
  '54000000-0000-0000-0000-000000000002',
  'Dataset ingestion failed.',
  'internal'
);

select results_eq(
  $$select status, ingestion_step, failure_category, failure_code
    from public.dataset_versions
    where id = '54000000-0000-0000-0000-000000000002'$$,
  $$values (
    'failed'::text, 'failed'::text, 'validation'::text,
    'validation_format'::text
  )$$,
  'failure finalization records the durable category'
);

select ok(
  (select ingestion_runtime_ms >= 900
   from public.dataset_versions
   where id = '54000000-0000-0000-0000-000000000002'),
  'failure finalization records runtime'
);

select ok(
  public.cancel_dataset_ingestion(
    '54000000-0000-0000-0000-000000000003'
  ),
  'cancellation atomically updates an active ingestion'
);

select results_eq(
  $$select status, failure_category, failure_code, ingestion_runtime_ms >= 900
    from public.dataset_versions
    where id = '54000000-0000-0000-0000-000000000003'$$,
  $$values ('failed'::text, 'cancelled'::text, 'cancelled'::text, true)$$,
  'cancellation records category, code, and runtime atomically'
);

select * from finish();
rollback;
