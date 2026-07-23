-- Keep allowlist-based admin access reversible without losing paid-plan state.

alter table public.account_entitlements
  add column if not exists admin_override boolean not null default false,
  add column if not exists admin_previous_plan text check (
    admin_previous_plan in ('free', 'pro')
  ),
  add column if not exists admin_previous_subscription_status text check (
    admin_previous_subscription_status in (
      'inactive', 'incomplete', 'incomplete_expired', 'trialing', 'active',
      'past_due', 'canceled', 'unpaid', 'paused'
    )
  );

update public.account_entitlements
set admin_override = true,
  admin_previous_plan = 'free',
  admin_previous_subscription_status = 'inactive'
where plan = 'admin' and not admin_override;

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
    (
      current_entitlement.plan = 'admin'
      and not current_entitlement.admin_override
    )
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
    plan = case
      when public.account_entitlements.admin_override then 'admin'
      else excluded.plan
    end,
    subscription_status = case
      when public.account_entitlements.admin_override then 'active'
      else excluded.subscription_status
    end,
    stripe_customer_id = coalesce(
      excluded.stripe_customer_id,
      public.account_entitlements.stripe_customer_id
    ),
    stripe_subscription_id = excluded.stripe_subscription_id,
    stripe_price_id = excluded.stripe_price_id,
    stripe_livemode = excluded.stripe_livemode,
    billing_event_created = excluded.billing_event_created,
    current_period_end = excluded.current_period_end,
    cancel_at_period_end = excluded.cancel_at_period_end,
    admin_previous_plan = case
      when public.account_entitlements.admin_override then excluded.plan
      else public.account_entitlements.admin_previous_plan
    end,
    admin_previous_subscription_status = case
      when public.account_entitlements.admin_override
      then excluded.subscription_status
      else public.account_entitlements.admin_previous_subscription_status
    end;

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

create or replace function public.reconcile_admin_entitlement(
  p_user_id uuid,
  p_enabled boolean
) returns boolean
language plpgsql
security definer
set search_path = ''
as $$
begin
  if not exists (select 1 from auth.users where users.id = p_user_id) then
    raise exception 'User does not exist' using errcode = '23503';
  end if;

  if p_enabled then
    insert into public.account_entitlements (
      user_id, plan, subscription_status, admin_override,
      admin_previous_plan, admin_previous_subscription_status
    ) values (
      p_user_id, 'admin', 'active', true, 'free', 'inactive'
    )
    on conflict (user_id) do update set
      admin_previous_plan = case
        when public.account_entitlements.admin_override
        then public.account_entitlements.admin_previous_plan
        when public.account_entitlements.plan = 'pro' then 'pro'
        else 'free'
      end,
      admin_previous_subscription_status = case
        when public.account_entitlements.admin_override
        then public.account_entitlements.admin_previous_subscription_status
        else public.account_entitlements.subscription_status
      end,
      plan = 'admin',
      subscription_status = 'active',
      admin_override = true;
  else
    update public.account_entitlements
    set plan = coalesce(admin_previous_plan, 'free'),
      subscription_status = coalesce(
        admin_previous_subscription_status, 'inactive'
      ),
      admin_override = false,
      admin_previous_plan = null,
      admin_previous_subscription_status = null
    where user_id = p_user_id and admin_override;
  end if;
  return true;
end;
$$;

revoke all on function public.reconcile_admin_entitlement(uuid, boolean)
  from public, anon, authenticated;
grant execute on function public.reconcile_admin_entitlement(uuid, boolean)
  to service_role;
