begin;

create extension if not exists pgtap with schema extensions;
select plan(15);

select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.dataset_versions'::regclass
    and conname = 'dataset_versions_parent_version_id_fkey'), 'c',
  'dataset version descendants cascade with the dataset');
select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.analysis_plans'::regclass
    and conname = 'analysis_plans_dataset_version_id_fkey'), 'c',
  'analysis plans cascade with dataset versions');
select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.analysis_plans'::regclass
    and conname = 'analysis_plans_supersedes_id_fkey'), 'c',
  'superseded analysis plans cascade');
select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.analyses'::regclass
    and conname = 'analyses_dataset_version_id_fkey'), 'c',
  'analyses cascade with dataset versions');
select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.experiments'::regclass
    and conname = 'experiments_dataset_version_id_fkey'), 'c',
  'experiments cascade with dataset versions');
select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.dataset_transform_requests'::regclass
    and conname = 'dataset_transform_requests_source_version_id_fkey'), 'c',
  'transform requests cascade from source versions');
select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.dataset_transform_requests'::regclass
    and conname = 'dataset_transform_requests_output_version_id_fkey'), 'c',
  'transform requests cascade from output versions');
select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.batch_predictions'::regclass
    and conname = 'batch_predictions_input_version_id_fkey'), 'c',
  'batch predictions cascade from input versions');
select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.batch_predictions'::regclass
    and conname = 'batch_predictions_output_version_id_fkey'), 'c',
  'batch predictions cascade from output versions');
select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.model_versions'::regclass
    and conname = 'model_versions_experiment_id_fkey'), 'c',
  'models cascade with experiments');
select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.model_versions'::regclass
    and conname = 'model_versions_candidate_id_fkey'), 'c',
  'models cascade with candidates');
select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.deployments'::regclass
    and conname = 'deployments_active_model_version_id_fkey'), 'c',
  'deployments cascade with active models');
select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.deployment_history'::regclass
    and conname = 'deployment_history_model_version_id_fkey'), 'c',
  'deployment history cascades with models');
select is((select confdeltype::text from pg_constraint
  where conrelid = 'public.prediction_events'::regclass
    and conname = 'prediction_events_model_version_id_fkey'), 'c',
  'prediction events cascade with models');

select is((select count(*)::integer from pg_trigger
  where tgname in (
    'dataset_versions_cleanup_lineage',
    'analyses_cleanup_lineage',
    'experiments_cleanup_lineage',
    'model_versions_cleanup_lineage'
  ) and not tgisinternal), 4,
  'dataset-derived resource deletes remove their lineage edges');

select * from finish();
rollback;
