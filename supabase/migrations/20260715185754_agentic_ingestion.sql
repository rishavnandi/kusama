alter table public.dataset_versions
  add column error_message text,
  add column updated_at timestamptz not null default now();

create table public.agent_threads (
  id uuid primary key default gen_random_uuid(),
  dataset_version_id uuid not null references public.dataset_versions(id) on delete cascade,
  owner_id uuid not null references auth.users(id) on delete cascade,
  title text not null default 'Dataset analysis',
  model_messages jsonb not null default '[]'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (dataset_version_id, owner_id)
);

create table public.agent_messages (
  id bigint generated always as identity primary key,
  thread_id uuid not null references public.agent_threads(id) on delete cascade,
  role text not null check (role in ('user', 'assistant')),
  content text not null check (length(content) > 0),
  created_at timestamptz not null default now()
);

create index agent_messages_thread_id_created_at_idx
  on public.agent_messages(thread_id, created_at);

alter table public.agent_threads enable row level security;
alter table public.agent_messages enable row level security;

grant all on table public.agent_threads to service_role;
grant all on table public.agent_messages to service_role;
grant usage, select on sequence public.agent_messages_id_seq to service_role;
