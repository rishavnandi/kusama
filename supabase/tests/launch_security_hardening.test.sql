begin;

create extension if not exists pgtap with schema extensions;
select plan(40);

insert into auth.users (id, email) values
  ('1f000000-0000-0000-0000-000000000001', 'launch-owner@kusama.test');
insert into public.workspaces (id, name, billing_owner_id) values
  ('2f000000-0000-0000-0000-000000000001', 'Launch workspace',
   '1f000000-0000-0000-0000-000000000001'),
  ('2f000000-0000-0000-0000-000000000002', 'Second launch workspace',
   '1f000000-0000-0000-0000-000000000001');
insert into public.workspace_members (workspace_id, user_id, role) values
  ('2f000000-0000-0000-0000-000000000001',
   '1f000000-0000-0000-0000-000000000001', 'owner'),
  ('2f000000-0000-0000-0000-000000000002',
   '1f000000-0000-0000-0000-000000000001', 'owner');
insert into public.projects (id, workspace_id, name) values
  ('3f000000-0000-0000-0000-000000000001',
   '2f000000-0000-0000-0000-000000000001', 'Launch project'),
  ('3f000000-0000-0000-0000-000000000002',
   '2f000000-0000-0000-0000-000000000002', 'Second launch project');

create temporary table expected_ingestion_cost as
select private.worst_case_ingestion_cost() as cost;
grant select on expected_ingestion_cost to service_role;

set local role service_role;

create temporary table upload_intent as
select * from public.create_dataset_upload_intent(
  '1f000000-0000-0000-0000-000000000001',
  '2f000000-0000-0000-0000-000000000001',
  '3f000000-0000-0000-0000-000000000001',
  'Launch data', 'launch.csv', 'csv', 100,
  'launch-upload-key-0000000000000001'
);

select isnt(
  (select upload_expires_at from public.dataset_versions
   where id = (select version_id from upload_intent)),
  null,
  'upload intents receive a server-side expiry'
);
select is(
  (select source_size_bytes from public.dataset_versions
   where id = (select version_id from upload_intent)),
  100::bigint,
  'source size remains immutable when normalized size is later recorded'
);
select is(
  (select compute_cost_estimate_usd from public.dataset_versions
   where id = (select version_id from upload_intent)),
  (select cost from expected_ingestion_cost),
  'upload intents reserve the full wrapper and parser compute cost'
);
select throws_ok(
  $$select * from public.create_dataset_upload_intent(
    '1f000000-0000-0000-0000-000000000001',
    '2f000000-0000-0000-0000-000000000001',
    '3f000000-0000-0000-0000-000000000001',
    'Second data', 'second.csv', 'csv', 100,
    'launch-upload-key-0000000000000002'
  )$$,
  'P0001',
  'Concurrent dataset ingestion quota exceeded',
  'free accounts cannot accumulate concurrent pending uploads'
);

reset role;
update public.dataset_versions
set upload_expires_at = now() - interval '1 minute'
where id = (select version_id from upload_intent);
set local role service_role;

select is(
  jsonb_array_length(public.claim_expired_upload_intents(10)),
  1,
  'expired upload intents are claimed for cleanup'
);
select is(
  jsonb_array_length(public.list_upload_cleanup_outbox(10)),
  1,
  'expired upload objects are durably queued for deletion'
);
select cmp_ok(
  jsonb_array_length(public.list_upload_cleanup_outbox(10) -> 0 -> 'object_paths'),
  '>=', 2,
  'cleanup includes source, normalized, and derived metadata paths'
);
select ok(public.complete_upload_cleanup(
  (select version_id from upload_intent), null
), 'successful object deletion settles the cleanup outbox');
select is(
  (select upload_status from public.dataset_versions
   where id = (select version_id from upload_intent)),
  'cancelled',
  'cleanup closes the upload lifecycle'
);

create temporary table failed_intent as
select * from public.create_dataset_upload_intent(
  '1f000000-0000-0000-0000-000000000001',
  '2f000000-0000-0000-0000-000000000001',
  '3f000000-0000-0000-0000-000000000001',
  'Invalid data', 'invalid.csv', 'csv', 100,
  'launch-upload-key-0000000000000003'
);
update public.dataset_versions set status = 'failed'
where id = (select version_id from failed_intent);
select is(
  jsonb_array_length(public.list_upload_cleanup_outbox(10)),
  1,
  'failed ingestion objects are automatically queued for cleanup'
);
select ok(public.complete_upload_cleanup(
  (select version_id from failed_intent), null
), 'failed ingestion cleanup settles durably');
select is(
  (select upload_status from public.dataset_versions
   where id = (select version_id from failed_intent)),
  'cancelled',
  'failed object cleanup releases its storage quota'
);

create temporary table second_workspace_intent as
select * from public.create_dataset_upload_intent(
  '1f000000-0000-0000-0000-000000000001',
  '2f000000-0000-0000-0000-000000000002',
  '3f000000-0000-0000-0000-000000000002',
  'Second workspace data', 'second-workspace.csv', 'csv', 100,
  'launch-upload-key-0000000000000004'
);
select throws_ok(
  $$select * from public.create_dataset_upload_intent(
    '1f000000-0000-0000-0000-000000000001',
    '2f000000-0000-0000-0000-000000000001',
    '3f000000-0000-0000-0000-000000000001',
    'Cross account data', 'cross-account.csv', 'csv', 100,
    'launch-upload-key-0000000000000005'
  )$$,
  'P0001',
  'Concurrent dataset ingestion quota exceeded',
  'account concurrency cannot be multiplied across workspaces'
);
update public.dataset_versions set status = 'failed'
where id = (select version_id from second_workspace_intent);
do $$
begin
  perform public.complete_upload_cleanup(
    (select version_id from second_workspace_intent), null
  );
end;
$$;

select public.reserve_api_operation(
  '1f000000-0000-0000-0000-000000000001',
  '2f000000-0000-0000-0000-000000000001', 'dataset.query'
) as reservation_id \gset
select throws_ok(
  $$select public.reserve_api_operation(
    '1f000000-0000-0000-0000-000000000001',
    '2f000000-0000-0000-0000-000000000002', 'dataset.rows'
  )$$,
  'P0001',
  'Dataset query quota exceeded',
  'database reservations cap concurrent expensive dataset reads'
);
select ok(public.settle_api_operation(
  :'reservation_id'::uuid, 'succeeded'
), 'dataset read reservations settle exactly once');
select lives_ok(
  $$with reserved as (
      select public.reserve_api_operation(
        '1f000000-0000-0000-0000-000000000001',
        '2f000000-0000-0000-0000-000000000002', 'dataset.remote_import'
      ) as id
    )
    select public.settle_api_operation(id, 'cancelled') from reserved$$,
  'remote downloads use their own pre-network reservation class'
);

reset role;
select cmp_ok(
  private.worst_case_run_cost(
    '{"cpu":16,"memory_mb":65536,"gpu":"B300","gpu_count":8,"timeout_seconds":3600}'
  ),
  '>', 25::numeric,
  'worst-case pricing reflects the full requested accelerator count and timeout'
);
select cmp_ok(
  private.worst_case_run_cost(
    '{"cpu":1,"memory_mb":2048,"gpu":"none","timeout_seconds":120}',
    'analysis.python'
  ),
  '>',
  private.worst_case_run_cost(
    '{"cpu":1,"memory_mb":2048,"gpu":"none","timeout_seconds":120}'
  ),
  'analysis reservations include the billable wrapper container'
);
select cmp_ok(
  private.worst_case_run_cost(
    '{"cpu":4,"memory_mb":16384,"gpu":"none","timeout_seconds":600}',
    'training.start'
  ),
  '>',
  private.worst_case_run_cost(
    '{"cpu":4,"memory_mb":16384,"gpu":"none","timeout_seconds":600}'
  ),
  'training reservations include the credentialed artifact wrapper'
);

-- The earlier assertions intentionally exercise Free limits. The remaining
-- cases create several independent derived-output lifecycles in one day.
insert into public.account_entitlements (
  user_id, plan, subscription_status
) values (
  '1f000000-0000-0000-0000-000000000001', 'pro', 'active'
) on conflict (user_id) do update
set plan = excluded.plan, subscription_status = excluded.subscription_status;

insert into public.datasets (id, project_id, name, slug) values (
  '4f000000-0000-0000-0000-000000000001',
  '3f000000-0000-0000-0000-000000000001',
  'Legacy transform data', 'legacy-transform-data'
);
insert into public.dataset_versions (
  id, dataset_id, version_number, status, source_filename, source_format,
  source_path, normalized_path, row_count, column_count, size_bytes,
  completeness, duplicate_percentage, created_by
) values (
  '5f000000-0000-0000-0000-000000000001',
  '4f000000-0000-0000-0000-000000000001', 1, 'ready', 'source.parquet',
  'parquet', 'legacy/source.parquet', 'legacy/source.parquet', 2, 2, 100,
  100, 0, '1f000000-0000-0000-0000-000000000001'
);
insert into public.runs (
  id, project_id, actor_id, command_type, command_payload,
  idempotency_key, status
) values (
  '6f000000-0000-0000-0000-000000000003',
  '3f000000-0000-0000-0000-000000000001',
  '1f000000-0000-0000-0000-000000000001',
  'dataset.transform', '{}', repeat('e', 20), 'running'
);
insert into public.dataset_versions (
  id, dataset_id, version_number, status, source_filename, source_format,
  source_path, normalized_path, row_count, column_count, size_bytes,
  completeness, duplicate_percentage, upload_status, created_by,
  parent_version_id
) values (
  '5f000000-0000-0000-0000-000000000002',
  '4f000000-0000-0000-0000-000000000001', 2, 'processing',
  'transformation.parquet', 'parquet', 'legacy/output.parquet',
  'legacy/output.parquet', 0, 0, 0, 0, 0, 'uploaded',
  '1f000000-0000-0000-0000-000000000001',
  '5f000000-0000-0000-0000-000000000001'
);
insert into public.dataset_transform_requests (
  run_id, source_version_id, output_version_id, name, sql, confirmed_at
) values (
  '6f000000-0000-0000-0000-000000000003',
  '5f000000-0000-0000-0000-000000000001',
  '5f000000-0000-0000-0000-000000000002',
  'Legacy transform', 'select * from dataset', now()
);
select is(
  private.dataset_output_run_id(
    '5f000000-0000-0000-0000-000000000002'
  ),
  '6f000000-0000-0000-0000-000000000003'::uuid,
  'legacy random transform output IDs resolve to their run reservation'
);
select lives_ok(
  $$update public.dataset_versions
    set status = 'ready', row_count = 2, column_count = 2, size_bytes = 100
    where id = '5f000000-0000-0000-0000-000000000002'$$,
  'legacy transform outputs settle without leaking their reservation'
);
select results_eq(
  $$select status, dataset_version_id
    from public.dataset_output_reservations
    where run_id = '6f000000-0000-0000-0000-000000000003'$$,
  $$values (
    'completed'::text,
    '5f000000-0000-0000-0000-000000000002'::uuid
  )$$,
  'legacy transform settlement links the random output dataset'
);

insert into public.runs (
  id, project_id, actor_id, command_type, command_payload,
  idempotency_key, status
) values (
  '6f000000-0000-0000-0000-000000000004',
  '3f000000-0000-0000-0000-000000000001',
  '1f000000-0000-0000-0000-000000000001',
  'dataset.transform', '{}', repeat('c', 20), 'queued'
);
insert into public.dataset_transform_requests (
  run_id, source_version_id, name, sql, confirmed_at
) values (
  '6f000000-0000-0000-0000-000000000004',
  '5f000000-0000-0000-0000-000000000001',
  'Cancelled transform', 'select * from dataset', now()
);
select public.prepare_transform_run(
  '6f000000-0000-0000-0000-000000000004'
);
insert into public.remote_executions (
  completion_token, run_id, execution_kind, external_execution_id,
  dispatch_started_at, status, expires_at
) values (
  '7f000000-0000-0000-0000-000000000004',
  '6f000000-0000-0000-0000-000000000004',
  'dataset.transform', 'fc-cancelled-transform', now(), 'running',
  now() + interval '10 minutes'
);
update public.runs set status = 'cancelled'
where id = '6f000000-0000-0000-0000-000000000004';
select results_eq(
  $$select versions.status, versions.upload_status
    from public.dataset_transform_requests requests
    join public.dataset_versions versions
      on versions.id = requests.output_version_id
    where requests.run_id =
      '6f000000-0000-0000-0000-000000000004'$$,
  $$values ('failed'::text, 'cancelling'::text)$$,
  'cancelled transforms cannot strand a processing output dataset'
);
select is(
  (select status from public.dataset_output_reservations
   where run_id = '6f000000-0000-0000-0000-000000000004'),
  'released',
  'cancelled transforms release their derived storage reservation'
);
select is(
  (select count(*) from public.upload_cleanup_outbox
   where dataset_version_id =
     '6f000000-0000-0000-0000-000000000004'),
  1::bigint,
  'cancelled transform objects are durably queued for deletion'
);
select is(
  jsonb_array_length(public.list_upload_cleanup_outbox(10)),
  0,
  'cleanup cannot race a remote transform that may still upload'
);
do $$
begin
  perform public.cancel_persisted_remote_execution(
    '6f000000-0000-0000-0000-000000000004', null
  );
end;
$$;
select ok(public.acknowledge_remote_cancellation(
  '7f000000-0000-0000-0000-000000000004'
), 'the provider stop acknowledgement is durable');
select is(
  jsonb_array_length(public.list_upload_cleanup_outbox(10)),
  1,
  'cleanup becomes eligible only after remote compute is stopped'
);
do $$
begin
  perform public.complete_upload_cleanup(
    '6f000000-0000-0000-0000-000000000004', null
  );
end;
$$;
set local role service_role;

select lives_ok(
  $$insert into public.runs (
      id, project_id, actor_id, command_type, command_payload,
      idempotency_key, status
    ) values (
      '6f000000-0000-0000-0000-000000000002',
      '3f000000-0000-0000-0000-000000000001',
      '1f000000-0000-0000-0000-000000000001',
      'prediction.batch', '{}', repeat('d', 20), 'queued'
    )$$,
  'derived dataset runs reserve storage before compute starts'
);
select is(
  (select status from public.dataset_output_reservations
   where run_id = '6f000000-0000-0000-0000-000000000002'),
  'reserved',
  'derived storage reservation is durable'
);
insert into public.remote_executions (
  completion_token, run_id, execution_kind, external_execution_id,
  dispatch_started_at, status, expires_at
) values (
  '7f000000-0000-0000-0000-000000000002',
  '6f000000-0000-0000-0000-000000000002',
  'prediction.batch', 'fc-cancelled-batch', now(), 'running',
  now() + interval '10 minutes'
);
update public.runs set status = 'cancelled'
where id = '6f000000-0000-0000-0000-000000000002';
select is(
  (select status from public.dataset_output_reservations
   where run_id = '6f000000-0000-0000-0000-000000000002'),
  'released',
  'cancelled derived compute releases its storage reservation'
);
select is(
  jsonb_array_length(public.list_run_output_cleanup_outbox(10)),
  0,
  'run output cleanup waits while remote compute may still upload'
);
do $$
begin
  perform public.cancel_persisted_remote_execution(
    '6f000000-0000-0000-0000-000000000002', null
  );
end;
$$;
select ok(public.acknowledge_remote_cancellation(
  '7f000000-0000-0000-0000-000000000002'
), 'batch provider stop acknowledgement is durable');
select is(
  jsonb_array_length(public.list_run_output_cleanup_outbox(10)),
  1,
  'failed derived output paths remain durably queued for storage cleanup'
);
select ok(public.complete_run_output_cleanup(
  '6f000000-0000-0000-0000-000000000002', null
), 'derived storage cleanup settles durably');

select lives_ok(
  $$insert into public.runs (
      id, project_id, actor_id, command_type, command_payload,
      idempotency_key, status, started_at
    ) values (
      '6f000000-0000-0000-0000-000000000001',
      '3f000000-0000-0000-0000-000000000001',
      '1f000000-0000-0000-0000-000000000001',
      'analysis.python',
      '{"compute":{"cpu":1,"memory_mb":2048,"gpu":"none","timeout_seconds":120}}',
      repeat('f', 20), 'running', now()
    )$$,
  'bounded compute can start under the workspace budget'
);
update public.runs set status = 'cancelled'
where id = '6f000000-0000-0000-0000-000000000001';
select lives_ok(
  $$select public.record_run_compute_usage(
    '6f000000-0000-0000-0000-000000000001', 1000
  )$$,
  'cancelled remote compute is still metered'
);
select results_eq(
  $$select terminal_status, retail_cost_usd > 0
    from public.run_compute_usage
    where run_id = '6f000000-0000-0000-0000-000000000001'$$,
  $$values ('cancelled'::text, true)$$,
  'metering records the terminal outcome and real retail cost'
);
select ok(
  (select price_snapshot -> 'child_profile' is not null
   from public.run_compute_usage
   where run_id = '6f000000-0000-0000-0000-000000000001'),
  'analysis metering records the nested Sandbox profile'
);
select is(
  (select count(*) from public.usage_ledger
   where run_id = '6f000000-0000-0000-0000-000000000001'),
  1::bigint,
  'late cancellation metering cannot bypass the usage ledger'
);

select * from finish();
rollback;
