alter table public.prediction_events
  drop constraint prediction_events_deployment_id_fkey,
  add constraint prediction_events_deployment_id_fkey
    foreign key (deployment_id)
    references public.deployments(id)
    on delete cascade;

alter table public.batch_predictions
  drop constraint batch_predictions_deployment_id_fkey,
  add constraint batch_predictions_deployment_id_fkey
    foreign key (deployment_id)
    references public.deployments(id)
    on delete cascade;
