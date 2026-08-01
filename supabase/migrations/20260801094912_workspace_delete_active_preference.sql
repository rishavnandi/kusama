-- A user's active project preference cannot be nulled because the column is
-- intentionally NOT NULL. Remove preferences pointing at the workspace being
-- deleted; the next project-context lookup recreates a valid fallback.

create or replace function public.delete_workspace(
  p_workspace_id uuid,
  p_user_id uuid
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  project_count integer;
  dataset_count integer;
  run_count integer;
begin
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(p_workspace_id::text, 0)
  );
  perform pg_catalog.set_config('private.workspace_deletion', 'on', true);

  if not exists (
    select 1
    from public.workspace_members
    where workspace_id = p_workspace_id
      and user_id = p_user_id
      and role = 'owner'
  ) then
    raise exception 'Workspace owner access is required' using errcode = '42501';
  end if;

  if not exists (
    select 1 from public.workspaces where id = p_workspace_id
  ) then
    raise exception 'Workspace not found' using errcode = 'P0002';
  end if;

  select count(*)::integer into project_count
  from public.projects where workspace_id = p_workspace_id;

  select count(*)::integer into dataset_count
  from public.datasets
  join public.projects on projects.id = datasets.project_id
  where projects.workspace_id = p_workspace_id;

  select count(*)::integer into run_count
  from public.runs
  join public.projects on projects.id = runs.project_id
  where projects.workspace_id = p_workspace_id;

  create temp table _workspace_projects on commit drop as
    select id from public.projects where workspace_id = p_workspace_id;
  create temp table _workspace_versions on commit drop as
    select dataset_versions.id
    from public.dataset_versions
    join public.datasets on datasets.id = dataset_versions.dataset_id
    join public.projects on projects.id = datasets.project_id
    where projects.workspace_id = p_workspace_id;
  create temp table _workspace_runs on commit drop as
    select runs.id
    from public.runs
    join public.projects on projects.id = runs.project_id
    where projects.workspace_id = p_workspace_id;

  -- Preferences point at projects and use a restrictive foreign key. Delete
  -- the stale rows so the next context lookup can choose a valid project.
  delete from public.user_project_preferences
  where active_project_id in (select id from _workspace_projects);

  -- Remove leaf records before their referenced runs, versions, models, and
  -- artifacts. This is intentionally explicit so a new dependency fails
  -- closed instead of leaving a partially deleted workspace.
  delete from public.prediction_events
  where project_id in (select id from _workspace_projects);

  update public.deployments
  set active_model_version_id = null
  where project_id in (select id from _workspace_projects);

  delete from public.deployment_history
  where deployment_id in (
      select id from public.deployments
      where project_id in (select id from _workspace_projects)
    )
    or run_id in (select id from _workspace_runs);

  delete from public.batch_predictions
  where deployment_id in (
      select id from public.deployments
      where project_id in (select id from _workspace_projects)
    )
    or run_id in (select id from _workspace_runs)
    or input_version_id in (select id from _workspace_versions)
    or output_version_id in (select id from _workspace_versions);

  delete from public.prediction_api_keys
  where project_id in (select id from _workspace_projects);

  delete from public.deployments
  where project_id in (select id from _workspace_projects);

  delete from public.model_versions
  where project_id in (select id from _workspace_projects);

  delete from public.experiment_candidates
  where experiment_id in (
    select id from public.experiments
    where project_id in (select id from _workspace_projects)
  );

  delete from public.experiments
  where project_id in (select id from _workspace_projects);

  delete from public.analysis_outputs
  where run_id in (select id from _workspace_runs)
     or analysis_id in (
       select id from public.analyses
       where project_id in (select id from _workspace_projects)
     );

  delete from public.analyses
  where project_id in (select id from _workspace_projects);

  update public.analysis_plans
  set supersedes_id = null
  where project_id in (select id from _workspace_projects);
  delete from public.analysis_plans
  where project_id in (select id from _workspace_projects);

  delete from public.provenance_manifests
  where project_id in (select id from _workspace_projects);

  delete from public.artifacts
  where project_id in (select id from _workspace_projects);

  delete from public.dataset_transform_requests
  where run_id in (select id from _workspace_runs)
     or source_version_id in (select id from _workspace_versions)
     or output_version_id in (select id from _workspace_versions);

  delete from public.training_run_requests
  where run_id in (select id from _workspace_runs);

  delete from public.agent_threads
  where dataset_version_id in (select id from _workspace_versions);

  delete from public.resource_lineage
  where project_id in (select id from _workspace_projects);

  delete from public.agent_usage_events
  where project_id in (select id from _workspace_projects)
     or dataset_version_id in (select id from _workspace_versions);

  delete from public.remote_executions
  where run_id in (select id from _workspace_runs)
     or dataset_version_id in (select id from _workspace_versions);

  delete from public.billing_usage_outbox
  where run_id in (select id from _workspace_runs);

  delete from public.run_compute_usage
  where workspace_id = p_workspace_id
     or run_id in (select id from _workspace_runs);

  delete from public.usage_ledger
  where workspace_id = p_workspace_id
     or project_id in (select id from _workspace_projects)
     or run_id in (select id from _workspace_runs);

  delete from public.run_approvals
  where run_id in (select id from _workspace_runs);

  delete from public.runs
  where id in (select id from _workspace_runs);

  delete from public.dataset_columns
  where dataset_version_id in (select id from _workspace_versions);

  delete from public.dataset_versions
  where id in (select id from _workspace_versions);

  delete from public.datasets
  where project_id in (select id from _workspace_projects);

  delete from public.connections
  where project_id in (select id from _workspace_projects);

  delete from public.notification_outbox
  where workspace_id = p_workspace_id;
  delete from public.notification_preferences
  where workspace_id = p_workspace_id;
  delete from public.workspace_invitations
  where workspace_id = p_workspace_id;
  delete from public.workspace_budgets
  where workspace_id = p_workspace_id;

  delete from public.projects
  where id in (select id from _workspace_projects);

  delete from public.workspace_members
  where workspace_id = p_workspace_id;

  -- Project and membership audit triggers emit delete events during teardown;
  -- remove those final rows before deleting the workspace they reference.
  delete from public.audit_events
  where workspace_id = p_workspace_id;

  delete from public.workspaces
  where id = p_workspace_id;

  if not found then
    raise exception 'Workspace could not be deleted';
  end if;

  return jsonb_build_object(
    'workspace_id', p_workspace_id,
    'projects_deleted', project_count,
    'datasets_deleted', dataset_count,
    'runs_deleted', run_count
  );
end;
$$;

revoke all on function public.delete_workspace(uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.delete_workspace(uuid, uuid)
  to service_role;

-- The owner-preservation trigger protects ordinary membership edits. A full
-- workspace teardown is the intentional exception, since the parent row and
-- all of its members are being removed atomically.
create or replace function private.preserve_workspace_owner()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if pg_catalog.current_setting('private.workspace_deletion', true) = 'on' then
    return case when tg_op = 'DELETE' then old else new end;
  end if;

  if old.role <> 'owner'
    or (tg_op = 'UPDATE' and new.role = 'owner') then
    return case when tg_op = 'DELETE' then old else new end;
  end if;

  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(old.workspace_id::text, 1)
  );

  if not exists (
    select 1
    from public.workspace_members
    where workspace_members.workspace_id = old.workspace_id
      and workspace_members.user_id <> old.user_id
      and workspace_members.role = 'owner'
  ) then
    raise exception 'A workspace must retain at least one owner'
      using errcode = '23514';
  end if;

  return case when tg_op = 'DELETE' then old else new end;
end;
$$;
