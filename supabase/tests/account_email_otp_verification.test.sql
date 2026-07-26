begin;

create extension if not exists pgtap with schema extensions;
select plan(15);

insert into auth.users (id, email) values
  ('1d000000-0000-0000-0000-000000000001', 'otp@kusama.test'),
  ('1d000000-0000-0000-0000-000000000002', 'otp-retry@kusama.test');
insert into public.workspaces (id, name) values
  ('2d000000-0000-0000-0000-000000000001', 'OTP workspace');
insert into public.workspace_members (workspace_id, user_id, role) values (
  '2d000000-0000-0000-0000-000000000001',
  '1d000000-0000-0000-0000-000000000001',
  'owner'
);
insert into public.notification_outbox (
  id, workspace_id, user_id, event_key, template
) values (
  '3d000000-0000-0000-0000-000000000001',
  '2d000000-0000-0000-0000-000000000001',
  '1d000000-0000-0000-0000-000000000001',
  'otp-notification', 'run_succeeded'
);

set local role service_role;

select is(
  public.issue_account_email_otp(
    '1d000000-0000-0000-0000-000000000001',
    repeat('a', 64),
    pg_catalog.now() + interval '10 minutes'
  ),
  'issued',
  'service role can issue an email OTP'
);

select throws_ok(
  $$select public.issue_account_email_otp(
    '1d000000-0000-0000-0000-000000000001',
    repeat('b', 64),
    pg_catalog.now() + interval '10 minutes'
  )$$,
  'P0001',
  'Email verification code was requested too recently',
  'issuance is rate limited per account'
);

select is(
  public.verify_account_email_otp(
    '1d000000-0000-0000-0000-000000000001',
    repeat('b', 64)
  ),
  false,
  'an incorrect code hash is rejected'
);

select is(
  (
    select attempts
    from public.account_email_verifications
    where user_id = '1d000000-0000-0000-0000-000000000001'
  ),
  1::smallint,
  'incorrect verification increments the attempt count'
);

select is(
  public.verify_account_email_otp(
    '1d000000-0000-0000-0000-000000000001',
    repeat('a', 64)
  ),
  true,
  'the issued code hash verifies the account'
);

select ok(
  (
    select verified_at is not null
      and code_hash is null
      and expires_at is null
    from public.account_email_verifications
    where user_id = '1d000000-0000-0000-0000-000000000001'
  ),
  'successful verification removes reusable code material'
);

select is(
  public.issue_account_email_otp(
    '1d000000-0000-0000-0000-000000000002',
    repeat('c', 64),
    pg_catalog.now() + interval '10 minutes'
  ),
  'issued',
  'a retry fixture OTP is issued'
);

select is(
  public.release_account_email_otp(
    '1d000000-0000-0000-0000-000000000002',
    repeat('c', 64)
  ),
  true,
  'a failed matching email delivery releases its OTP cooldown'
);

select is(
  public.record_notification_delivery_failure(
    '3d000000-0000-0000-0000-000000000001',
    'Transactional email delivery failed.'
  ),
  1::smallint,
  'notification delivery failures increment atomically'
);

do $$
begin
  perform public.record_notification_delivery_failure(
    '3d000000-0000-0000-0000-000000000001', 'failed'
  );
  perform public.record_notification_delivery_failure(
    '3d000000-0000-0000-0000-000000000001', 'failed'
  );
  perform public.record_notification_delivery_failure(
    '3d000000-0000-0000-0000-000000000001', 'failed'
  );
  perform public.record_notification_delivery_failure(
    '3d000000-0000-0000-0000-000000000001', 'failed'
  );
end;
$$;

select ok(
  (
    select delivery_attempts = 5 and abandoned_at is not null
    from public.notification_outbox
    where id = '3d000000-0000-0000-0000-000000000001'
  ),
  'a poison notification is abandoned after five attempts'
);

reset role;

select is(
  has_function_privilege(
    'authenticated',
    'public.issue_account_email_otp(uuid,text,timestamptz)',
    'execute'
  ),
  false,
  'authenticated clients cannot issue OTP records directly'
);

select is(
  has_table_privilege(
    'authenticated',
    'public.account_email_verifications',
    'select'
  ),
  false,
  'authenticated clients cannot read OTP hashes'
);

select is(
  has_function_privilege(
    'authenticated',
    'public.record_notification_delivery_failure(uuid,text)',
    'execute'
  ),
  false,
  'authenticated clients cannot mutate notification delivery state'
);

select is(
  public.email_otp_access_token_hook(
    '{"claims":{"role":"authenticated","app_metadata":{"provider":"google"}}}'::jsonb
  ) -> 'claims' ->> 'role',
  'anon',
  'unverified Google sessions receive no direct database access'
);

select is(
  public.email_otp_access_token_hook(
    '{"claims":{"role":"authenticated","app_metadata":{"provider":"google","email_otp_verified":true}}}'::jsonb
  ) -> 'claims' ->> 'role',
  'authenticated',
  'verified Google sessions receive authenticated database access'
);

select * from finish();
rollback;
