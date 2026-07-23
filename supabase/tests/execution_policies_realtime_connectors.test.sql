begin;

create extension if not exists pgtap with schema extensions;
select plan(20);

insert into auth.users (id, email) values
  ('1a000000-0000-0000-0000-000000000001', 'execution@kusama.test');
insert into public.workspaces (id, name, billing_owner_id) values
  ('2a000000-0000-0000-0000-000000000001', 'Execution workspace',
   '1a000000-0000-0000-0000-000000000001');
insert into public.workspace_members (workspace_id, user_id, role) values
  ('2a000000-0000-0000-0000-000000000001',
   '1a000000-0000-0000-0000-000000000001', 'owner');
insert into public.projects (id, workspace_id, name) values
  ('3a000000-0000-0000-0000-000000000001',
   '2a000000-0000-0000-0000-000000000001', 'Execution project');
insert into public.datasets (id, project_id, name, slug) values
  ('4a000000-0000-0000-0000-000000000001',
   '3a000000-0000-0000-0000-000000000001', 'Training data', 'training');
insert into public.dataset_versions (
  id, dataset_id, version_number, status, source_filename, source_format,
  source_path, normalized_path, row_count, column_count, size_bytes,
  completeness, duplicate_percentage, created_by
) values (
  '5a000000-0000-0000-0000-000000000001',
  '4a000000-0000-0000-0000-000000000001', 1, 'ready', 'data.csv',
  'csv', 'source.csv', 'normalized.parquet', 10, 2, 100, 100, 0,
  '1a000000-0000-0000-0000-000000000001'
);

set local role service_role;

select is(
  public.get_execution_policy('1a000000-0000-0000-0000-000000000001') ->> 'plan',
  'free', 'missing subscriptions use the free execution policy'
);
select is(
  (public.get_execution_policy('1a000000-0000-0000-0000-000000000001')
    ->> 'max_runtime_seconds')::integer,
  120, 'free compute has a short hard timeout'
);

create temporary table accepted_run as select public.submit_product_run(
  '1a000000-0000-0000-0000-000000000001',
  '3a000000-0000-0000-0000-000000000001', 'training.start',
  '{"dataset_version_id":"5a000000-0000-0000-0000-000000000001","name":"Small model","approved":false,"config":{"target":"label","task":"binary_classification","primary_metric":"accuracy","compute":{"cpu":1,"memory_mb":2048,"gpu":"none","timeout_seconds":120}}}',
  repeat('a', 20)
) as value;

select is(
  (select value #>> '{compute_profile,gpu}' from accepted_run),
  'none', 'accepted compute is normalized onto the run'
);
select is(
  (select (value #>> '{compute_profile,gpu_count}')::integer from accepted_run),
  0, 'CPU-only runs normalize the GPU count to zero'
);
select throws_ok(
  $$select public.submit_product_run(
    '1a000000-0000-0000-0000-000000000001',
    '3a000000-0000-0000-0000-000000000001', 'training.start',
    '{"dataset_version_id":"5a000000-0000-0000-0000-000000000001","name":"GPU model","approved":true,"config":{"target":"label","task":"binary_classification","primary_metric":"accuracy","compute":{"cpu":1,"memory_mb":2048,"gpu":"T4","timeout_seconds":120}}}',
    repeat('b', 20)
  )$$,
  'P0001', 'Compute selection exceeds the account plan',
  'free accounts cannot select paid accelerators'
);
update public.runs set status = 'queued'
where id = (select (value ->> 'id')::uuid from accepted_run);
select throws_ok(
  $$select public.submit_product_run(
    '1a000000-0000-0000-0000-000000000001',
    '3a000000-0000-0000-0000-000000000001', 'training.start',
    '{"dataset_version_id":"5a000000-0000-0000-0000-000000000001","name":"Second model","approved":true,"config":{"target":"label","task":"binary_classification","primary_metric":"accuracy"}}',
    repeat('c', 20)
  )$$,
  'P0001', 'Concurrent compute run limit reached',
  'actor-level concurrency is enforced atomically'
);

create temporary table reservation as select public.reserve_agent_usage(
  '1a000000-0000-0000-0000-000000000001',
  '3a000000-0000-0000-0000-000000000001',
  '5a000000-0000-0000-0000-000000000001'
) as value;
select is((select (value ->> 'max_seconds')::integer from reservation), 45,
  'free chat reservations carry their execution timeout');
select is((select (value ->> 'remaining_tokens')::integer from reservation), 8000,
  'chat reservations atomically reserve a bounded token allowance');
select throws_ok(
  $$select public.reserve_agent_usage(
    '1a000000-0000-0000-0000-000000000001',
    '3a000000-0000-0000-0000-000000000001',
    '5a000000-0000-0000-0000-000000000001'
  )$$,
  'P0001', 'Concurrent agent usage limit reached',
  'agent reservations prevent concurrent usage abuse'
);
select ok(public.settle_agent_usage(
  (select (value ->> 'id')::uuid from reservation), 'succeeded', 100, 25, 500
), 'agent reservations settle token and runtime usage once');

select lives_ok(
  $$insert into public.connections (
    project_id, provider, name, external_account_id, toolkit, status, created_by
  ) values (
    '3a000000-0000-0000-0000-000000000001', 'composio', 'Gmail',
    'ca_test', 'gmail', 'active',
    '1a000000-0000-0000-0000-000000000001'
  )$$,
  'managed connections store identity without OAuth credentials'
);
select lives_ok(
  $$select public.submit_product_run(
    '1a000000-0000-0000-0000-000000000001',
    '3a000000-0000-0000-0000-000000000001', 'connector.action',
    ('{"connection_id":"' || (
      select id::text from public.connections where external_account_id = 'ca_test'
    ) || '","action":"email_analysis","recipient_email":"owner@kusama.test","subject":"Result","body":"Complete","approved":true}')::jsonb,
    repeat('f', 20)
  )$$,
  'connector actions use their own quota instead of compute concurrency'
);
select throws_ok(
  $$select public.submit_product_run(
    '1a000000-0000-0000-0000-000000000001',
    '3a000000-0000-0000-0000-000000000001', 'connector.import',
    ('{"connection_id":"' || (
      select id::text from public.connections where external_account_id = 'ca_test'
    ) || '","resource":"drive-file","name":"Wrong toolkit","approved":true}')::jsonb,
    repeat('d', 20)
  )$$,
  '22023', 'Connection is not available for this action',
  'connector commands require the matching toolkit'
);
update public.runs set status = 'cancelled'
where id = (select (value ->> 'id')::uuid from accepted_run);
select lives_ok(
  $$insert into public.connections (
    project_id, provider, name, external_account_id, toolkit, status, created_by
  ) values (
    '3a000000-0000-0000-0000-000000000001', 'composio', 'Google Drive',
    'ca_drive', 'googledrive', 'active',
    '1a000000-0000-0000-0000-000000000001'
  )$$,
  'Drive connections can be scoped independently'
);
create temporary table connector_run as select public.submit_product_run(
  '1a000000-0000-0000-0000-000000000001',
  '3a000000-0000-0000-0000-000000000001', 'connector.import',
  ('{"connection_id":"' || (
    select id::text from public.connections where external_account_id = 'ca_drive'
  ) || '","resource":"file-1","name":"Drive data","approved":true}')::jsonb,
  repeat('e', 20)
) as value;
select ok(public.start_run((select (value ->> 'id')::uuid from connector_run)),
  'connector imports enter the shared running state');
create temporary table connector_meter as select public.record_run_compute_usage(
  (select (value ->> 'id')::uuid from connector_run), 10000
) as value;
select is(
  (select (value ->> 'cost_usd')::numeric from connector_meter),
  0::numeric,
  'free compute is cost-accounted without creating a customer charge'
);
select results_eq(
  $$select provider_cost_usd > 0, billed_cost_usd, (
      select count(*) from public.billing_usage_outbox
      where run_id = run_compute_usage.run_id
    )
    from public.run_compute_usage
    where run_id = (select (value ->> 'id')::uuid from connector_run)$$,
  $$values (true, 0::numeric, 0::bigint)$$,
  'compute usage retains its rate snapshot and only queues billable plans'
);
select ok(public.complete_product_run_v2(
  (select (value ->> 'id')::uuid from connector_run),
  '{"artifacts":[],"provenance":{"command":{},"environment":{},"inputs":[],"outputs":[]},"cost_usd":0,"dataset_storage_path":"project/connector/data.parquet","row_count":1,"column_count":1,"size_bytes":10,"preview":[{"value":1}],"profile":{"row_count":1,"column_count":1,"size_bytes":10,"completeness":100,"duplicate_percentage":0,"health_status":"healthy","distribution_path":"project/connector/distributions.json","distribution_status":"complete","columns":[{"name":"value","type":"BIGINT","null_percentage":0,"unique_count":1,"sample":1,"minimum":1,"maximum":1,"mean":1,"standard_deviation":0,"outlier_percentage":0}]}}'::jsonb
), 'connector completion and profile hydration commit atomically');
select results_eq(
  $$select dataset_versions.status, count(dataset_columns.id)
    from public.dataset_versions
    left join public.dataset_columns on dataset_columns.dataset_version_id = dataset_versions.id
    where dataset_versions.id = (select (value ->> 'id')::uuid from connector_run)
    group by dataset_versions.status$$,
  $$values ('ready'::text, 1::bigint)$$,
  'connector datasets are queryable with column metadata when visible'
);
select policies_are(
  'realtime', 'messages', array[
    'Project members can receive dataset status broadcasts',
    'Project members can receive lifecycle broadcasts'
  ], 'private realtime channels retain both project policies'
);

select * from finish();
rollback;
