-- Make Stripe entitlement updates monotonic and compute usage delivery exclusive.

alter table public.account_entitlements
  add column if not exists stripe_livemode boolean,
  add column if not exists billing_event_created bigint not null default 0;

create unique index if not exists account_entitlements_stripe_customer_unique
on public.account_entitlements (stripe_customer_id)
where stripe_customer_id is not null;

create unique index if not exists account_entitlements_stripe_subscription_unique
on public.account_entitlements (stripe_subscription_id)
where stripe_subscription_id is not null;

drop function if exists public.apply_billing_event(
  text, text, boolean, uuid, uuid, text, text, text, text, text,
  timestamptz, boolean
);

create or replace function public.apply_billing_event(
  p_event_id text,
  p_event_type text,
  p_event_created bigint,
  p_livemode boolean,
  p_user_id uuid,
  p_workspace_id uuid,
  p_plan text,
  p_subscription_status text,
  p_customer_id text,
  p_subscription_id text,
  p_price_id text,
  p_current_period_end timestamptz,
  p_cancel_at_period_end boolean
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  current_entitlement public.account_entitlements%rowtype;
begin
  if p_event_created <= 0
    or p_plan not in ('free', 'pro')
    or p_subscription_status not in (
      'inactive', 'incomplete', 'incomplete_expired', 'trialing', 'active',
      'past_due', 'canceled', 'unpaid', 'paused'
    )
    or (
      p_plan = 'pro'
      and (
        p_subscription_status not in ('active', 'trialing')
        or p_customer_id is null
        or p_subscription_id is null
        or p_price_id is null
      )
    ) then
    raise exception 'Invalid billing entitlement' using errcode = '22023';
  end if;
  if not exists (select 1 from auth.users where users.id = p_user_id) then
    raise exception 'User does not exist' using errcode = '23503';
  end if;
  if p_customer_id is not null and exists (
    select 1 from public.account_entitlements
    where stripe_customer_id = p_customer_id and user_id <> p_user_id
  ) then
    raise exception 'Stripe customer is already linked' using errcode = '23505';
  end if;
  if p_subscription_id is not null and exists (
    select 1 from public.account_entitlements
    where stripe_subscription_id = p_subscription_id and user_id <> p_user_id
  ) then
    raise exception 'Stripe subscription is already linked'
      using errcode = '23505';
  end if;

  insert into public.billing_webhook_events (event_id, event_type, livemode)
  values (p_event_id, p_event_type, p_livemode)
  on conflict (event_id) do nothing;
  if not found then
    return false;
  end if;

  select * into current_entitlement
  from public.account_entitlements
  where user_id = p_user_id
  for update;

  if current_entitlement.user_id is not null and (
    current_entitlement.plan = 'admin'
    or current_entitlement.billing_event_created > p_event_created
    or (
      p_plan = 'free'
      and current_entitlement.subscription_status in ('active', 'trialing')
      and current_entitlement.stripe_subscription_id is distinct from
        p_subscription_id
    )
  ) then
    return false;
  end if;

  insert into public.account_entitlements (
    user_id, plan, subscription_status, stripe_customer_id,
    stripe_subscription_id, stripe_price_id, stripe_livemode,
    billing_event_created, current_period_end, cancel_at_period_end
  ) values (
    p_user_id, p_plan, p_subscription_status, p_customer_id,
    p_subscription_id, p_price_id, p_livemode, p_event_created,
    p_current_period_end, coalesce(p_cancel_at_period_end, false)
  )
  on conflict (user_id) do update set
    plan = excluded.plan,
    subscription_status = excluded.subscription_status,
    stripe_customer_id = coalesce(
      excluded.stripe_customer_id,
      public.account_entitlements.stripe_customer_id
    ),
    stripe_subscription_id = excluded.stripe_subscription_id,
    stripe_price_id = excluded.stripe_price_id,
    stripe_livemode = excluded.stripe_livemode,
    billing_event_created = excluded.billing_event_created,
    current_period_end = excluded.current_period_end,
    cancel_at_period_end = excluded.cancel_at_period_end;

  if p_workspace_id is not null and exists (
    select 1 from public.workspaces
    where workspaces.id = p_workspace_id
      and workspaces.billing_owner_id = p_user_id
  ) then
    insert into public.workspace_budgets (workspace_id, stripe_customer_id)
    values (p_workspace_id, p_customer_id)
    on conflict (workspace_id) do update set
      stripe_customer_id = coalesce(
        excluded.stripe_customer_id,
        public.workspace_budgets.stripe_customer_id
      );
  end if;
  return true;
end;
$$;

revoke all on function public.apply_billing_event(
  text, text, bigint, boolean, uuid, uuid, text, text, text, text, text,
  timestamptz, boolean
) from public, anon, authenticated;
grant execute on function public.apply_billing_event(
  text, text, bigint, boolean, uuid, uuid, text, text, text, text, text,
  timestamptz, boolean
) to service_role;

alter table public.billing_usage_outbox
  add column if not exists claimed_at timestamptz,
  add column if not exists claim_token uuid,
  add column if not exists next_attempt_at timestamptz not null default now(),
  add column if not exists failed_at timestamptz;

create or replace function public.claim_billing_usage_events(
  p_worker_id uuid,
  p_limit integer default 100
) returns table(
  run_id uuid,
  stripe_customer_id text,
  amount_microusd bigint
)
language sql
security definer
set search_path = ''
as $$
  with candidates as (
    select outbox.run_id
    from public.billing_usage_outbox as outbox
    join public.runs on runs.id = outbox.run_id
    where outbox.reported_at is null
      and outbox.failed_at is null
      and outbox.next_attempt_at <= now()
      and (
        outbox.claimed_at is null
        or outbox.claimed_at < now() - interval '10 minutes'
      )
      and runs.status = 'succeeded'
    order by outbox.created_at
    for update of outbox skip locked
    limit greatest(1, least(p_limit, 100))
  )
  update public.billing_usage_outbox as outbox
  set claimed_at = now(), claim_token = p_worker_id
  from candidates
  where outbox.run_id = candidates.run_id
  returning outbox.run_id, outbox.stripe_customer_id,
    outbox.amount_microusd;
$$;

create or replace function public.complete_billing_usage_event(
  p_run_id uuid,
  p_worker_id uuid
) returns boolean
language sql
security definer
set search_path = ''
as $$
  with completed as (
    update public.billing_usage_outbox
    set reported_at = now(), attempts = attempts + 1, last_error = null,
      claimed_at = null, claim_token = null
    where run_id = p_run_id
      and claim_token = p_worker_id
      and reported_at is null
    returning 1
  )
  select exists(select 1 from completed);
$$;

create or replace function public.release_billing_usage_event(
  p_run_id uuid,
  p_worker_id uuid,
  p_error text
) returns boolean
language sql
security definer
set search_path = ''
as $$
  with released as (
    update public.billing_usage_outbox
    set attempts = attempts + 1,
      last_error = left(p_error, 500),
      claimed_at = null,
      claim_token = null,
      next_attempt_at = now() + make_interval(
        secs => least(3600, (30 * power(2, least(attempts, 7)))::integer)
      ),
      failed_at = case
        when attempts + 1 >= 8
          or created_at < now() - interval '20 hours'
        then now()
        else null
      end
    where run_id = p_run_id
      and claim_token = p_worker_id
      and reported_at is null
    returning 1
  )
  select exists(select 1 from released);
$$;

revoke all on function public.claim_billing_usage_events(uuid, integer)
  from public, anon, authenticated;
revoke all on function public.complete_billing_usage_event(uuid, uuid)
  from public, anon, authenticated;
revoke all on function public.release_billing_usage_event(uuid, uuid, text)
  from public, anon, authenticated;
grant execute on function public.claim_billing_usage_events(uuid, integer)
  to service_role;
grant execute on function public.complete_billing_usage_event(uuid, uuid)
  to service_role;
grant execute on function public.release_billing_usage_event(uuid, uuid, text)
  to service_role;

do $$
begin
  if not exists (
    select 1 from pg_catalog.pg_publication_tables
    where pubname = 'supabase_realtime'
      and schemaname = 'public'
      and tablename = 'account_entitlements'
  ) then
    alter publication supabase_realtime
      add table public.account_entitlements;
  end if;
end;
$$;
