begin;

create extension if not exists pgtap with schema extensions;
select plan(16);

insert into auth.users (id, email) values
  ('1b000000-0000-0000-0000-000000000001', 'billing@kusama.test');

select ok(
  not has_table_privilege(
    'authenticated', 'public.account_entitlements', 'INSERT'
  ),
  'authenticated users cannot create their own entitlement'
);
select ok(
  not has_table_privilege(
    'authenticated', 'public.account_entitlements', 'UPDATE'
  ),
  'authenticated users cannot upgrade their own entitlement'
);
select ok(
  not has_table_privilege(
    'authenticated', 'public.account_entitlements', 'DELETE'
  ),
  'authenticated users cannot delete entitlement state'
);
select ok(
  not has_function_privilege(
    'authenticated',
    'public.apply_billing_event(text,text,bigint,boolean,uuid,uuid,text,text,text,text,text,timestamptz,boolean)',
    'EXECUTE'
  ),
  'authenticated users cannot invoke the Stripe webhook writer'
);
select ok(
  not has_function_privilege(
    'authenticated',
    'public.claim_billing_usage_events(uuid,integer)',
    'EXECUTE'
  ),
  'authenticated users cannot claim metered billing events'
);
select ok(
  not has_function_privilege(
    'authenticated',
    'public.reconcile_admin_entitlement(uuid,boolean)',
    'EXECUTE'
  ),
  'authenticated users cannot grant themselves an admin override'
);

set local role service_role;

select ok(public.apply_billing_event(
  'evt_active', 'customer.subscription.updated', 200, false,
  '1b000000-0000-0000-0000-000000000001', null, 'pro', 'active',
  'cus_secure', 'sub_secure', 'price_pro', null, false
), 'a valid active subscription grants Pro');

select ok(public.reconcile_admin_entitlement(
  '1b000000-0000-0000-0000-000000000001', true
), 'the service role can grant an allowlist admin override');

select results_eq(
  $$select plan, admin_override, admin_previous_plan
    from public.account_entitlements
    where user_id = '1b000000-0000-0000-0000-000000000001'$$,
  $$values ('admin'::text, true, 'pro'::text)$$,
  'the override preserves the paid plan provenance'
);

select ok(public.reconcile_admin_entitlement(
  '1b000000-0000-0000-0000-000000000001', false
), 'removing the address from the allowlist revokes its override');

select results_eq(
  $$select plan, subscription_status, admin_override
    from public.account_entitlements
    where user_id = '1b000000-0000-0000-0000-000000000001'$$,
  $$values ('pro'::text, 'active'::text, false)$$,
  'revocation restores the legitimate paid entitlement'
);

select is(public.apply_billing_event(
  'evt_stale', 'customer.subscription.deleted', 100, false,
  '1b000000-0000-0000-0000-000000000001', null, 'free', 'canceled',
  'cus_secure', 'sub_secure', null, null, false
), false, 'an older cancellation cannot overwrite current entitlement');

select results_eq(
  $$select plan, subscription_status
    from public.account_entitlements
    where user_id = '1b000000-0000-0000-0000-000000000001'$$,
  $$values ('pro'::text, 'active'::text)$$,
  'stale events leave the active plan unchanged'
);

select is(public.apply_billing_event(
  'evt_other_subscription', 'customer.subscription.deleted', 300, false,
  '1b000000-0000-0000-0000-000000000001', null, 'free', 'canceled',
  'cus_secure', 'sub_old', null, null, false
), false, 'cancellation of an old subscription cannot downgrade a replacement');

select results_eq(
  $$select stripe_subscription_id
    from public.account_entitlements
    where user_id = '1b000000-0000-0000-0000-000000000001'$$,
  $$values ('sub_secure'::text)$$,
  'the current subscription remains linked'
);

select is(public.apply_billing_event(
  'evt_active', 'customer.subscription.updated', 200, false,
  '1b000000-0000-0000-0000-000000000001', null, 'pro', 'active',
  'cus_secure', 'sub_secure', 'price_pro', null, false
), false, 'duplicate Stripe events are idempotent');

select * from finish();
rollback;
