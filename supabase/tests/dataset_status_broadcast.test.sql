begin;

create extension if not exists pgtap with schema extensions;
select plan(4);

insert into auth.users (id, email) values
  ('13000000-0000-0000-0000-000000000001', 'realtime-owner@kusama.test'),
  ('13000000-0000-0000-0000-000000000002', 'realtime-outsider@kusama.test');

insert into public.workspaces (id, name)
values ('23000000-0000-0000-0000-000000000001', 'Realtime workspace');

insert into public.workspace_members (workspace_id, user_id, role) values (
  '23000000-0000-0000-0000-000000000001',
  '13000000-0000-0000-0000-000000000001',
  'owner'
);

insert into public.projects (id, workspace_id, name) values (
  '33000000-0000-0000-0000-000000000001',
  '23000000-0000-0000-0000-000000000001',
  'Realtime project'
);

insert into public.datasets (id, project_id, name, slug) values (
  '43000000-0000-0000-0000-000000000001',
  '33000000-0000-0000-0000-000000000001',
  'Realtime dataset',
  'realtime-dataset'
);

insert into public.dataset_versions (
  id, dataset_id, version_number, status, source_filename, source_format,
  source_path, normalized_path, row_count, column_count, size_bytes,
  completeness, duplicate_percentage
) values (
  '53000000-0000-0000-0000-000000000001',
  '43000000-0000-0000-0000-000000000001',
  1, 'processing', 'realtime.csv', 'csv', 'realtime/source.csv',
  'realtime/normalized.parquet', 0, 0, 1, 0, 0
);

update public.dataset_versions
set status = 'ready'
where id = '53000000-0000-0000-0000-000000000001';

select results_eq(
  $$select event from realtime.messages
    where topic = 'project:33000000-0000-0000-0000-000000000001:dataset-status'
      and extension = 'broadcast'$$,
  array['dataset_status_changed'::text],
  'a status transition emits a project-scoped broadcast'
);

select results_eq(
  $$select payload ->> 'status' from realtime.messages
    where topic = 'project:33000000-0000-0000-0000-000000000001:dataset-status'
      and extension = 'broadcast'$$,
  array['ready'::text],
  'the broadcast contains only the durable status signal'
);

set local role authenticated;
set local request.jwt.claim.sub = '13000000-0000-0000-0000-000000000001';
set local realtime.topic = 'project:33000000-0000-0000-0000-000000000001:dataset-status';

select results_eq(
  $$select count(*) from realtime.messages
    where topic = realtime.topic() and extension = 'broadcast'$$,
  array[1::bigint],
  'project members can receive status broadcasts'
);

set local request.jwt.claim.sub = '13000000-0000-0000-0000-000000000002';

select results_eq(
  $$select count(*) from realtime.messages
    where topic = realtime.topic() and extension = 'broadcast'$$,
  array[0::bigint],
  'users outside the project cannot receive status broadcasts'
);

select * from finish();
rollback;
