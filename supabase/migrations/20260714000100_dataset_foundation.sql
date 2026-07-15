create table public.projects (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  created_at timestamptz not null default now()
);

create table public.datasets (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id) on delete cascade,
  name text not null,
  slug text not null,
  created_at timestamptz not null default now(),
  unique (project_id, slug)
);

create table public.dataset_versions (
  id uuid primary key default gen_random_uuid(),
  dataset_id uuid not null references public.datasets(id) on delete cascade,
  version_number integer not null check (version_number > 0),
  status text not null check (status in ('processing', 'ready', 'failed')),
  source_filename text not null,
  source_format text not null check (source_format in ('csv', 'parquet')),
  source_path text not null,
  normalized_path text not null,
  row_count bigint not null check (row_count >= 0),
  column_count integer not null check (column_count >= 0),
  size_bytes bigint not null check (size_bytes >= 0),
  completeness numeric(5, 2) not null,
  duplicate_percentage numeric(5, 2) not null,
  preview jsonb not null default '[]'::jsonb,
  created_at timestamptz not null default now(),
  unique (dataset_id, version_number)
);

create table public.dataset_columns (
  id bigint generated always as identity primary key,
  dataset_version_id uuid not null references public.dataset_versions(id) on delete cascade,
  position integer not null check (position >= 0),
  name text not null,
  data_type text not null,
  null_percentage numeric(5, 2) not null,
  unique_count bigint not null check (unique_count >= 0),
  sample jsonb,
  unique (dataset_version_id, position)
);

-- The unique (project_id, slug) constraint above already indexes project_id.
create index dataset_versions_dataset_id_idx
  on public.dataset_versions(dataset_id);
create index dataset_columns_dataset_version_id_idx
  on public.dataset_columns(dataset_version_id);

alter table public.projects enable row level security;
alter table public.datasets enable row level security;
alter table public.dataset_versions enable row level security;
alter table public.dataset_columns enable row level security;

grant all on table public.projects to service_role;
grant all on table public.datasets to service_role;
grant all on table public.dataset_versions to service_role;
grant all on table public.dataset_columns to service_role;
grant usage, select on sequence public.dataset_columns_id_seq to service_role;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'datasets',
  'datasets',
  false,
  52428800,
  array['text/csv', 'application/csv', 'application/vnd.apache.parquet', 'application/octet-stream']
)
on conflict (id) do nothing;

insert into public.projects (id, name)
values ('00000000-0000-0000-0000-000000000001', 'Local project')
on conflict (id) do nothing;
