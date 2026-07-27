create table public.account_email_verifications (
  user_id uuid primary key references auth.users(id) on delete cascade,
  code_hash text check (code_hash is null or length(code_hash) = 64),
  expires_at timestamptz,
  sent_at timestamptz,
  attempts smallint not null default 0 check (attempts between 0 and 5),
  verified_at timestamptz,
  updated_at timestamptz not null default now()
);

alter table public.account_email_verifications enable row level security;
revoke all on table public.account_email_verifications
  from public, anon, authenticated;
grant all on table public.account_email_verifications to service_role;

alter table public.notification_outbox
  add column delivery_attempts smallint not null default 0
    check (delivery_attempts between 0 and 5),
  add column last_error text,
  add column abandoned_at timestamptz;

create or replace function public.issue_account_email_otp(
  p_user_id uuid,
  p_code_hash text,
  p_expires_at timestamptz
)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  verification public.account_email_verifications%rowtype;
begin
  if length(p_code_hash) <> 64
    or p_expires_at <= pg_catalog.now()
    or p_expires_at > pg_catalog.now() + interval '15 minutes' then
    raise exception 'Invalid email verification request' using errcode = '22023';
  end if;

  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(p_user_id::text, 1)
  );
  select * into verification
  from public.account_email_verifications
  where user_id = p_user_id
  for update;

  if verification.verified_at is not null then
    return 'verified';
  end if;
  if verification.sent_at > pg_catalog.now() - interval '60 seconds' then
    raise exception 'Email verification code was requested too recently'
      using errcode = 'P0001';
  end if;

  insert into public.account_email_verifications (
    user_id, code_hash, expires_at, sent_at, attempts, updated_at
  ) values (
    p_user_id, p_code_hash, p_expires_at, pg_catalog.now(), 0, pg_catalog.now()
  )
  on conflict (user_id) do update set
    code_hash = excluded.code_hash,
    expires_at = excluded.expires_at,
    sent_at = excluded.sent_at,
    attempts = 0,
    updated_at = excluded.updated_at;

  return 'issued';
end;
$$;

create or replace function public.verify_account_email_otp(
  p_user_id uuid,
  p_code_hash text
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  verification public.account_email_verifications%rowtype;
begin
  select * into verification
  from public.account_email_verifications
  where user_id = p_user_id
  for update;

  if verification.verified_at is not null then
    return true;
  end if;
  if verification.user_id is null
    or verification.expires_at <= pg_catalog.now()
    or verification.attempts >= 5 then
    return false;
  end if;
  if verification.code_hash is distinct from p_code_hash then
    update public.account_email_verifications
    set attempts = attempts + 1, updated_at = pg_catalog.now()
    where user_id = p_user_id;
    return false;
  end if;

  update public.account_email_verifications
  set code_hash = null,
      expires_at = null,
      attempts = 0,
      verified_at = pg_catalog.now(),
      updated_at = pg_catalog.now()
  where user_id = p_user_id;
  return true;
end;
$$;

revoke all on function public.issue_account_email_otp(uuid, text, timestamptz)
  from public, anon, authenticated;
revoke all on function public.verify_account_email_otp(uuid, text)
  from public, anon, authenticated;
grant execute on function public.issue_account_email_otp(uuid, text, timestamptz)
  to service_role;
grant execute on function public.verify_account_email_otp(uuid, text)
  to service_role;

create or replace function public.release_account_email_otp(
  p_user_id uuid,
  p_code_hash text
)
returns boolean
language sql
security definer
set search_path = ''
as $$
  update public.account_email_verifications
  set code_hash = null,
      expires_at = null,
      sent_at = null,
      attempts = 0,
      updated_at = pg_catalog.now()
  where user_id = p_user_id
    and code_hash = p_code_hash
    and verified_at is null
  returning true;
$$;

revoke all on function public.release_account_email_otp(uuid, text)
  from public, anon, authenticated;
grant execute on function public.release_account_email_otp(uuid, text)
  to service_role;

create or replace function public.record_notification_delivery_failure(
  p_notification_id uuid,
  p_error text
)
returns smallint
language sql
security definer
set search_path = ''
as $$
  update public.notification_outbox
  set delivery_attempts = least(delivery_attempts + 1, 5),
      last_error = left(p_error, 500),
      abandoned_at = case
        when delivery_attempts + 1 >= 5 then pg_catalog.now()
        else abandoned_at
      end
  where id = p_notification_id
    and sent_at is null
    and abandoned_at is null
  returning delivery_attempts;
$$;

revoke all on function public.record_notification_delivery_failure(uuid, text)
  from public, anon, authenticated;
grant execute on function public.record_notification_delivery_failure(uuid, text)
  to service_role;

create or replace function public.email_otp_access_token_hook(event jsonb)
returns jsonb
language plpgsql
stable
set search_path = ''
as $$
declare
  claims jsonb := event -> 'claims';
  metadata jsonb := coalesce(claims -> 'app_metadata', '{}'::jsonb);
begin
  if metadata ->> 'provider' = 'google'
    and metadata -> 'email_otp_verified' = 'true'::jsonb then
    claims := pg_catalog.jsonb_set(claims, '{role}', '"authenticated"'::jsonb);
  else
    claims := pg_catalog.jsonb_set(claims, '{role}', '"anon"'::jsonb);
  end if;
  return pg_catalog.jsonb_build_object('claims', claims);
end;
$$;

grant usage on schema public to supabase_auth_admin;
grant execute on function public.email_otp_access_token_hook(jsonb)
  to supabase_auth_admin;
revoke execute on function public.email_otp_access_token_hook(jsonb)
  from public, anon, authenticated;
