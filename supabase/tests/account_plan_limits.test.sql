begin;

create extension if not exists pgtap with schema extensions;
select plan(11);

insert into auth.users (id, email) values
  ('19000000-0000-0000-0000-000000000001', 'free-limits@kusama.test'),
  ('19000000-0000-0000-0000-000000000002', 'pro-workspaces@kusama.test'),
  ('19000000-0000-0000-0000-000000000003', 'pro-projects@kusama.test'),
  ('19000000-0000-0000-0000-000000000004', 'admin@kusama.test');

set local role service_role;

select public.ensure_personal_project(
  '19000000-0000-0000-0000-000000000001'
);

select results_eq(
  $$select public.get_account_entitlement(
    '19000000-0000-0000-0000-000000000001'
  )$$,
  array['{"plan":"free","project_limit":1,"projects_used":1,"workspace_limit":1,"workspaces_used":1,"subscription_status":"inactive","stripe_customer_id":null,"stripe_subscription_id":null,"stripe_price_id":null,"current_period_end":null,"cancel_at_period_end":false}'::jsonb],
  'free accounts receive the complete product with one workspace and project'
);

select throws_ok(
  $$select public.create_project(
    '19000000-0000-0000-0000-000000000001',
    '19000000-0000-0000-0000-000000000001',
    'Blocked project'
  )$$,
  'P0001',
  'Project plan limit reached',
  'free accounts cannot create a second active project'
);

select throws_ok(
  $$select public.create_workspace_with_project(
    '19000000-0000-0000-0000-000000000001',
    'Blocked workspace',
    'Blocked project'
  )$$,
  'P0001',
  'Workspace plan limit reached',
  'free accounts cannot create a second workspace'
);

insert into public.account_entitlements (user_id, plan, subscription_status)
values
  ('19000000-0000-0000-0000-000000000002', 'pro', 'active'),
  ('19000000-0000-0000-0000-000000000003', 'pro', 'trialing'),
  ('19000000-0000-0000-0000-000000000004', 'admin', 'active');

select public.ensure_personal_project(
  '19000000-0000-0000-0000-000000000002'
);
select public.ensure_personal_project(
  '19000000-0000-0000-0000-000000000003'
);

select results_eq(
  $$select public.get_account_entitlement(
    '19000000-0000-0000-0000-000000000002'
  ) ->> 'plan'$$,
  array['pro'::text],
  'active subscriptions receive Pro limits'
);

select lives_ok(
  $$do $body$
  begin
    for index in 2..5 loop
      perform public.create_workspace_with_project(
        '19000000-0000-0000-0000-000000000002',
        'Workspace ' || index,
        'Project ' || index
      );
    end loop;
  end
  $body$;$$,
  'Pro accounts can create five workspaces and projects in total'
);

select results_eq(
  $$select (
    public.get_account_entitlement(
      '19000000-0000-0000-0000-000000000002'
    ) ->> 'workspaces_used'
  )::integer$$,
  array[5],
  'Pro workspace usage reaches the five-workspace limit'
);

select throws_ok(
  $$select public.create_workspace_with_project(
    '19000000-0000-0000-0000-000000000002',
    'Sixth workspace',
    'Sixth project'
  )$$,
  'P0001',
  'Workspace plan limit reached',
  'Pro accounts cannot create a sixth workspace'
);

select lives_ok(
  $$do $body$
  begin
    for index in 2..5 loop
      perform public.create_project(
        '19000000-0000-0000-0000-000000000003',
        '19000000-0000-0000-0000-000000000003',
        'Project ' || index
      );
    end loop;
  end
  $body$;$$,
  'Pro accounts can create five active projects in total'
);

select throws_ok(
  $$select public.create_project(
    '19000000-0000-0000-0000-000000000003',
    '19000000-0000-0000-0000-000000000003',
    'Sixth project'
  )$$,
  'P0001',
  'Project plan limit reached',
  'Pro accounts cannot create a sixth active project'
);

select public.ensure_personal_project(
  '19000000-0000-0000-0000-000000000004'
);
select lives_ok(
  $$select public.create_workspace_with_project(
    '19000000-0000-0000-0000-000000000004',
    'Admin workspace',
    'Admin project'
  )$$,
  'admin accounts are not blocked by account resource quotas'
);
select results_eq(
  $$select public.get_account_entitlement(
    '19000000-0000-0000-0000-000000000004'
  ) ->> 'workspace_limit'$$,
  array[null::text],
  'admin accounts expose an unlimited workspace allowance'
);

select * from finish();
rollback;
