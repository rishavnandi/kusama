-- Keep prediction quotas scoped to one credential and reserve capacity atomically.
alter table public.prediction_events
  add column prediction_api_key_id uuid;

alter table public.prediction_events
  add constraint prediction_events_prediction_api_key_id_fkey
  foreign key (prediction_api_key_id)
  references public.prediction_api_keys(id) on delete set null
  not valid;

create index prediction_events_key_occurred_idx
  on public.prediction_events(prediction_api_key_id, occurred_at desc);

create or replace function public.reserve_prediction_request(p_key_id uuid)
returns bigint
language plpgsql security definer set search_path = '' as $$
declare
  target_key public.prediction_api_keys%rowtype;
  target_deployment public.deployments%rowtype;
  recent_count bigint;
  event_id bigint;
begin
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(p_key_id::text, 0)
  );

  select * into target_key
  from public.prediction_api_keys
  where id = p_key_id
    and revoked_at is null
    and (expires_at is null or expires_at > now());
  if target_key.id is null then
    raise exception 'Prediction credential is not available' using errcode = '42501';
  end if;

  select * into target_deployment
  from public.deployments
  where id = target_key.deployment_id
    and project_id = target_key.project_id
    and status = 'active'
    and active_model_version_id is not null;
  if target_deployment.id is null then
    raise exception 'Deployment is not active' using errcode = '22023';
  end if;

  select count(*) into recent_count
  from public.prediction_events
  where prediction_api_key_id = target_key.id
    and occurred_at >= now() - interval '1 minute';
  if recent_count >= target_key.rate_limit_per_minute then
    raise exception 'Prediction rate limit exceeded' using errcode = 'P0001';
  end if;

  insert into public.prediction_events (
    project_id, deployment_id, model_version_id, prediction_api_key_id,
    status, schema_valid, aggregate
  ) values (
    target_key.project_id, target_deployment.id,
    target_deployment.active_model_version_id, target_key.id,
    'failed', false, '{"reserved":true}'::jsonb
  ) returning id into event_id;
  return event_id;
end;
$$;

revoke all on function public.reserve_prediction_request(uuid)
  from public, anon, authenticated;
grant execute on function public.reserve_prediction_request(uuid) to service_role;

-- Validate batch deployment ownership at the database boundary. The trigger also
-- protects future callers that bypass submit_product_run.
create or replace function private.validate_batch_prediction_scope()
returns trigger
language plpgsql security definer set search_path = '' as $$
declare
  run_project uuid;
  deployment_project uuid;
begin
  select project_id into run_project from public.runs where id = new.run_id;
  select project_id into deployment_project
  from public.deployments
  where id = new.deployment_id and status = 'active';

  if run_project is null
    or deployment_project is null
    or deployment_project is distinct from run_project then
    raise exception 'Deployment is not available for this project'
      using errcode = '22023';
  end if;
  return new;
end;
$$;

revoke all on function private.validate_batch_prediction_scope()
  from public, anon, authenticated;

create trigger batch_predictions_validate_scope
before insert or update of deployment_id, run_id on public.batch_predictions
for each row execute function private.validate_batch_prediction_scope();
