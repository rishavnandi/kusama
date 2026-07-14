alter table public.projects
  add column owner_id uuid references auth.users(id) on delete cascade;

create unique index projects_owner_id_key
  on public.projects (owner_id)
  where owner_id is not null;

create policy "Users can read their project"
on public.projects for select
to authenticated
using ((select auth.uid()) = owner_id);

create policy "Users can create their project"
on public.projects for insert
to authenticated
with check ((select auth.uid()) = owner_id);

create policy "Users can update their project"
on public.projects for update
to authenticated
using ((select auth.uid()) = owner_id)
with check ((select auth.uid()) = owner_id);

create policy "Users can delete their project"
on public.projects for delete
to authenticated
using ((select auth.uid()) = owner_id);

create policy "Users can read their datasets"
on public.datasets for select
to authenticated
using (
  exists (
    select 1 from public.projects
    where projects.id = datasets.project_id
      and projects.owner_id = (select auth.uid())
  )
);

create policy "Users can create their datasets"
on public.datasets for insert
to authenticated
with check (
  exists (
    select 1 from public.projects
    where projects.id = datasets.project_id
      and projects.owner_id = (select auth.uid())
  )
);

create policy "Users can read their dataset versions"
on public.dataset_versions for select
to authenticated
using (
  exists (
    select 1
    from public.datasets
    join public.projects on projects.id = datasets.project_id
    where datasets.id = dataset_versions.dataset_id
      and projects.owner_id = (select auth.uid())
  )
);

create policy "Users can create their dataset versions"
on public.dataset_versions for insert
to authenticated
with check (
  exists (
    select 1
    from public.datasets
    join public.projects on projects.id = datasets.project_id
    where datasets.id = dataset_versions.dataset_id
      and projects.owner_id = (select auth.uid())
  )
);

create policy "Users can read their dataset columns"
on public.dataset_columns for select
to authenticated
using (
  exists (
    select 1
    from public.dataset_versions
    join public.datasets on datasets.id = dataset_versions.dataset_id
    join public.projects on projects.id = datasets.project_id
    where dataset_versions.id = dataset_columns.dataset_version_id
      and projects.owner_id = (select auth.uid())
  )
);

create policy "Users can create their dataset columns"
on public.dataset_columns for insert
to authenticated
with check (
  exists (
    select 1
    from public.dataset_versions
    join public.datasets on datasets.id = dataset_versions.dataset_id
    join public.projects on projects.id = datasets.project_id
    where dataset_versions.id = dataset_columns.dataset_version_id
      and projects.owner_id = (select auth.uid())
  )
);

create policy "Users can read their dataset files"
on storage.objects for select
to authenticated
using (
  bucket_id = 'datasets'
  and (storage.foldername(name))[1] = (select auth.uid())::text
);

create policy "Users can create their dataset files"
on storage.objects for insert
to authenticated
with check (
  bucket_id = 'datasets'
  and (storage.foldername(name))[1] = (select auth.uid())::text
);
