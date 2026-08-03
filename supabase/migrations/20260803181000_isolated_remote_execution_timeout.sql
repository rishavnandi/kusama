-- Isolated training and batch prediction reserve orchestration time outside the
-- one-hour requested workload budget. Keep all other remote execution kinds at
-- the existing one-hour ceiling.
create or replace function public.prepare_remote_execution(
  p_completion_token uuid,
  p_execution_kind text,
  p_timeout_seconds integer,
  p_run_id uuid default null,
  p_dataset_version_id uuid default null
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  target_active boolean;
  maximum_timeout_seconds integer;
begin
  maximum_timeout_seconds := case
    when p_execution_kind in ('training.start', 'prediction.batch') then 3720
    else 3600
  end;

  if p_timeout_seconds not between 1 and maximum_timeout_seconds
    or p_execution_kind not in (
      'dataset.ingestion', 'dataset.transform', 'analysis.python',
      'training.start', 'prediction.batch', 'connector.import'
    )
    or ((p_run_id is not null)::integer + (p_dataset_version_id is not null)::integer) <> 1 then
    raise exception 'Invalid remote execution request' using errcode = '22023';
  end if;

  if p_run_id is not null then
    perform 1 from public.runs where id = p_run_id and status = 'running'
      for update;
    target_active := found;
  else
    perform 1 from public.dataset_versions
      where id = p_dataset_version_id and status = 'processing' for update;
    target_active := found;
  end if;
  if not target_active then return false; end if;

  insert into public.remote_executions (
    completion_token, run_id, dataset_version_id, execution_kind, expires_at
  ) values (
    p_completion_token, p_run_id, p_dataset_version_id, p_execution_kind,
    now() + make_interval(secs => p_timeout_seconds)
  ) on conflict (completion_token) do nothing;

  return exists(select 1 from public.remote_executions
    where completion_token = p_completion_token
      and run_id is not distinct from p_run_id
      and dataset_version_id is not distinct from p_dataset_version_id
      and execution_kind = p_execution_kind
      and status in ('prepared', 'running'));
end;
$$;
