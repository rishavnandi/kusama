-- Feature gates are read by privileged product-command functions only.
alter table public.feature_flags enable row level security;
revoke all on table public.feature_flags from public, anon, authenticated;
grant all on table public.feature_flags to service_role;
