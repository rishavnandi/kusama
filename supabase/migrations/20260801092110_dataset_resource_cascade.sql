-- Dataset deletion owns the complete derived resource chain. Keep the
-- run ledger separate, but do not leave analyses, experiments, models, or
-- deployments pointing at versions that no longer exist.

alter table public.dataset_versions
  drop constraint dataset_versions_parent_version_id_fkey,
  add constraint dataset_versions_parent_version_id_fkey
    foreign key (parent_version_id)
    references public.dataset_versions(id)
    on delete cascade;

alter table public.analysis_plans
  drop constraint analysis_plans_dataset_version_id_fkey,
  add constraint analysis_plans_dataset_version_id_fkey
    foreign key (dataset_version_id)
    references public.dataset_versions(id)
    on delete cascade;

alter table public.analysis_plans
  drop constraint analysis_plans_supersedes_id_fkey,
  add constraint analysis_plans_supersedes_id_fkey
    foreign key (supersedes_id)
    references public.analysis_plans(id)
    on delete cascade;

alter table public.analyses
  drop constraint analyses_dataset_version_id_fkey,
  add constraint analyses_dataset_version_id_fkey
    foreign key (dataset_version_id)
    references public.dataset_versions(id)
    on delete cascade;

alter table public.experiments
  drop constraint experiments_dataset_version_id_fkey,
  add constraint experiments_dataset_version_id_fkey
    foreign key (dataset_version_id)
    references public.dataset_versions(id)
    on delete cascade;

alter table public.dataset_transform_requests
  drop constraint dataset_transform_requests_source_version_id_fkey,
  add constraint dataset_transform_requests_source_version_id_fkey
    foreign key (source_version_id)
    references public.dataset_versions(id)
    on delete cascade;

alter table public.dataset_transform_requests
  drop constraint dataset_transform_requests_output_version_id_fkey,
  add constraint dataset_transform_requests_output_version_id_fkey
    foreign key (output_version_id)
    references public.dataset_versions(id)
    on delete cascade;

alter table public.batch_predictions
  drop constraint batch_predictions_input_version_id_fkey,
  add constraint batch_predictions_input_version_id_fkey
    foreign key (input_version_id)
    references public.dataset_versions(id)
    on delete cascade;

alter table public.batch_predictions
  drop constraint batch_predictions_output_version_id_fkey,
  add constraint batch_predictions_output_version_id_fkey
    foreign key (output_version_id)
    references public.dataset_versions(id)
    on delete cascade;

alter table public.model_versions
  drop constraint model_versions_experiment_id_fkey,
  add constraint model_versions_experiment_id_fkey
    foreign key (experiment_id)
    references public.experiments(id)
    on delete cascade;

alter table public.model_versions
  drop constraint model_versions_candidate_id_fkey,
  add constraint model_versions_candidate_id_fkey
    foreign key (candidate_id)
    references public.experiment_candidates(id)
    on delete cascade;

alter table public.deployments
  drop constraint deployments_active_model_version_id_fkey,
  add constraint deployments_active_model_version_id_fkey
    foreign key (active_model_version_id)
    references public.model_versions(id)
    on delete cascade;

alter table public.deployment_history
  drop constraint deployment_history_model_version_id_fkey,
  add constraint deployment_history_model_version_id_fkey
    foreign key (model_version_id)
    references public.model_versions(id)
    on delete cascade;

alter table public.prediction_events
  drop constraint prediction_events_model_version_id_fkey,
  add constraint prediction_events_model_version_id_fkey
    foreign key (model_version_id)
    references public.model_versions(id)
    on delete cascade;

-- Lineage uses typed text IDs instead of foreign keys, so clean those edges
-- when a dataset-derived resource is removed by the cascades above.
create or replace function private.cleanup_resource_lineage_on_delete()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  delete from public.resource_lineage
  where upstream_id = old.id::text
     or downstream_id = old.id::text;
  return old;
end;
$$;

create trigger dataset_versions_cleanup_lineage
after delete on public.dataset_versions
for each row execute function private.cleanup_resource_lineage_on_delete();

create trigger analyses_cleanup_lineage
after delete on public.analyses
for each row execute function private.cleanup_resource_lineage_on_delete();

create trigger experiments_cleanup_lineage
after delete on public.experiments
for each row execute function private.cleanup_resource_lineage_on_delete();

create trigger model_versions_cleanup_lineage
after delete on public.model_versions
for each row execute function private.cleanup_resource_lineage_on_delete();
