create or replace function private.broadcast_dataset_status_change()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  project_id uuid;
begin
  select datasets.project_id into project_id
  from public.datasets
  where datasets.id = new.dataset_id;

  if project_id is not null then
    perform realtime.send(
      jsonb_build_object(
        'version_id', new.id,
        'status', new.status
      ),
      'dataset_status_changed',
      'project:' || project_id::text || ':dataset-status',
      true
    );
  end if;

  return null;
end;
$$;

revoke all on function private.broadcast_dataset_status_change() from public;

create trigger dataset_versions_broadcast_status_change
after update of status on public.dataset_versions
for each row
when (old.status is distinct from new.status)
execute function private.broadcast_dataset_status_change();

create policy "Project members can receive dataset status broadcasts"
on realtime.messages
for select
to authenticated
using (
  extension = 'broadcast'
  and case
    when (select realtime.topic())
      ~ '^project:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}:dataset-status$'
    then (
      select private.project_role(
        split_part((select realtime.topic()), ':', 2)::uuid
      )
    ) is not null
    else false
  end
);
