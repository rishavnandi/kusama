alter table public.agent_threads
  add column lock_token uuid,
  add column lock_expires_at timestamptz;

create or replace function public.claim_agent_thread(
  p_thread_id uuid,
  p_lock_token uuid,
  p_lease_seconds integer
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  claim jsonb;
begin
  update public.agent_threads
  set
    lock_token = p_lock_token,
    lock_expires_at = pg_catalog.now()
      + greatest(p_lease_seconds, 1) * interval '1 second'
  where id = p_thread_id
    and (lock_token is null or lock_expires_at <= pg_catalog.now())
  returning pg_catalog.jsonb_build_object(
    'model_messages', model_messages
  ) into claim;

  return claim;
end;
$$;

create or replace function public.release_agent_thread(
  p_thread_id uuid,
  p_lock_token uuid
)
returns void
language sql
security definer
set search_path = ''
as $$
  update public.agent_threads
  set lock_token = null, lock_expires_at = null
  where id = p_thread_id and lock_token = p_lock_token;
$$;

revoke all on function public.claim_agent_thread(uuid, uuid, integer) from public;
revoke all on function public.release_agent_thread(uuid, uuid) from public;
grant execute on function public.claim_agent_thread(uuid, uuid, integer)
  to service_role;
grant execute on function public.release_agent_thread(uuid, uuid)
  to service_role;
