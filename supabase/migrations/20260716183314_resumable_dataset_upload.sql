alter table public.dataset_versions
  add column upload_key text,
  add column ingestion_claimed_at timestamptz;

create unique index concurrently dataset_versions_upload_key_idx
  on public.dataset_versions(upload_key)
  where upload_key is not null;
