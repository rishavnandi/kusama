begin;

create extension if not exists pgtap with schema extensions;
select plan(2);

select is(
  (
    select confdeltype::text
    from pg_constraint
    where conrelid = 'public.prediction_events'::regclass
      and conname = 'prediction_events_deployment_id_fkey'
  ),
  'c',
  'deployment prediction events cascade when their deployment is deleted'
);

select is(
  (
    select confdeltype::text
    from pg_constraint
    where conrelid = 'public.batch_predictions'::regclass
      and conname = 'batch_predictions_deployment_id_fkey'
  ),
  'c',
  'batch prediction results cascade when their deployment is deleted'
);

select * from finish();
rollback;
