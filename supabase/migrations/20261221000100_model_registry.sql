-- AREX Model Registry: publicaciones inmutables y artefactos deduplicados por contenido.
begin;

create table if not exists arex_agent.published_models (
    model_id uuid primary key,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    company_id uuid references public.empresas(id) on delete cascade,
    source_project_id uuid not null,
    name text not null check (length(btrim(name)) between 1 and 120),
    description text not null default '' check (length(description) <= 1000),
    category text not null check (length(btrim(category)) between 1 and 80),
    status text not null default 'draft'
        check (status in ('draft', 'in_validation', 'validated', 'published', 'stale', 'archived')),
    current_version integer check (current_version is null or current_version > 0),
    source_revision bigint not null check (source_revision >= 0),
    validation jsonb not null default '{}'::jsonb check (jsonb_typeof(validation) = 'object'),
    revision bigint not null default 1 check (revision > 0),
    created_by uuid not null references auth.users(id),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    archived_at timestamptz,
    check (
        (company_id is null and scope = 'user:' || owner_id::text)
        or (company_id is not null and scope = 'company:' || company_id::text)
    ),
    unique (model_id, scope, owner_id)
);

create index if not exists published_models_scope_status_updated_idx
    on arex_agent.published_models(scope, status, updated_at desc, model_id);
create index if not exists published_models_project_idx
    on arex_agent.published_models(scope, source_project_id, status);

create table if not exists arex_agent.published_model_versions (
    model_id uuid not null,
    version integer not null check (version > 0),
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    source_project_id uuid not null,
    source_revision bigint not null check (source_revision > 0),
    snapshot jsonb not null check (jsonb_typeof(snapshot) = 'object'),
    validation jsonb not null check (jsonb_typeof(validation) = 'object'),
    snapshot_sha256 text not null check (snapshot_sha256 ~ '^[0-9a-f]{64}$'),
    published_by uuid not null references auth.users(id),
    published_at timestamptz not null default now(),
    primary key (model_id, version),
    unique (model_id, version, scope, owner_id),
    foreign key (model_id, scope, owner_id)
        references arex_agent.published_models(model_id, scope, owner_id) on delete cascade
);

create index if not exists published_model_versions_history_idx
    on arex_agent.published_model_versions(model_id, version desc);

create table if not exists arex_agent.published_model_artifacts (
    scope text not null,
    artifact_sha256 text not null check (artifact_sha256 ~ '^[0-9a-f]{64}$'),
    created_by uuid references auth.users(id) on delete set null,
    artifact bytea not null check (octet_length(artifact) <= 67108864),
    artifact_metadata jsonb not null check (jsonb_typeof(artifact_metadata) = 'object'),
    created_at timestamptz not null default now(),
    primary key (scope, artifact_sha256)
);

create table if not exists arex_agent.published_model_sources (
    model_id uuid not null,
    version integer not null,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    source_id uuid not null,
    artifact_sha256 text not null,
    source_metadata jsonb not null check (jsonb_typeof(source_metadata) = 'object'),
    primary key (model_id, version, source_id),
    foreign key (model_id, version, scope, owner_id)
        references arex_agent.published_model_versions(model_id, version, scope, owner_id) on delete cascade,
    foreign key (scope, artifact_sha256)
        references arex_agent.published_model_artifacts(scope, artifact_sha256)
);

create index if not exists published_model_sources_lookup_idx
    on arex_agent.published_model_sources(model_id, version, source_id);

create or replace function arex_agent.cleanup_unreferenced_model_artifact()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, arex_agent
as $$
begin
    delete from arex_agent.published_model_artifacts a
    where a.scope = old.scope and a.artifact_sha256 = old.artifact_sha256
      and not exists (
          select 1 from arex_agent.published_model_sources s
          where s.scope = old.scope and s.artifact_sha256 = old.artifact_sha256
      );
    return old;
end;
$$;
revoke all on function arex_agent.cleanup_unreferenced_model_artifact() from public, anon, authenticated;
drop trigger if exists published_model_sources_cleanup_artifact on arex_agent.published_model_sources;
create trigger published_model_sources_cleanup_artifact
    after delete on arex_agent.published_model_sources
    for each row execute function arex_agent.cleanup_unreferenced_model_artifact();

alter table arex_agent.published_models enable row level security;
alter table arex_agent.published_model_versions enable row level security;
alter table arex_agent.published_model_artifacts enable row level security;
alter table arex_agent.published_model_sources enable row level security;

drop policy if exists published_models_read on arex_agent.published_models;
create policy published_models_read on arex_agent.published_models
    for select to arex_agent_runtime
    using (scope = (select arex_agent.scope()) and (select arex_agent.access_level()) is not null);

drop policy if exists published_models_insert on arex_agent.published_models;
create policy published_models_insert on arex_agent.published_models
    for insert to arex_agent_runtime
    with check (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and created_by = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
    );

drop policy if exists published_models_update on arex_agent.published_models;
create policy published_models_update on arex_agent.published_models
    for update to arex_agent_runtime
    using (
        scope = (select arex_agent.scope())
        and (owner_id = (select arex_agent.actor()) or (select arex_agent.access_level()) = 'admin_empresa')
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
    )
    with check (
        scope = (select arex_agent.scope())
        and (owner_id = (select arex_agent.actor()) or (select arex_agent.access_level()) = 'admin_empresa')
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
    );

drop policy if exists published_model_versions_read on arex_agent.published_model_versions;
create policy published_model_versions_read on arex_agent.published_model_versions
    for select to arex_agent_runtime
    using (
        scope = (select arex_agent.scope())
        and exists (
            select 1 from arex_agent.published_models m
            where m.model_id = published_model_versions.model_id and m.scope = published_model_versions.scope
        )
        and (select arex_agent.access_level()) is not null
    );
drop policy if exists published_model_versions_insert on arex_agent.published_model_versions;
create policy published_model_versions_insert on arex_agent.published_model_versions
    for insert to arex_agent_runtime
    with check (
        scope = (select arex_agent.scope())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (
            select 1 from arex_agent.published_models m
            where m.model_id = published_model_versions.model_id and m.scope = published_model_versions.scope
              and m.owner_id = published_model_versions.owner_id
              and (m.owner_id = (select arex_agent.actor()) or (select arex_agent.access_level()) = 'admin_empresa')
        )
    );

drop policy if exists published_model_artifacts_read on arex_agent.published_model_artifacts;
create policy published_model_artifacts_read on arex_agent.published_model_artifacts
    for select to arex_agent_runtime
    using (scope = (select arex_agent.scope()) and (select arex_agent.access_level()) is not null);
drop policy if exists published_model_artifacts_insert on arex_agent.published_model_artifacts;
create policy published_model_artifacts_insert on arex_agent.published_model_artifacts
    for insert to arex_agent_runtime
    with check (
        scope = (select arex_agent.scope()) and created_by = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
    );

drop policy if exists published_model_sources_read on arex_agent.published_model_sources;
create policy published_model_sources_read on arex_agent.published_model_sources
    for select to arex_agent_runtime
    using (
        scope = (select arex_agent.scope())
        and (select arex_agent.access_level()) is not null
        and exists (
            select 1 from arex_agent.published_models m
            where m.model_id = published_model_sources.model_id and m.scope = published_model_sources.scope
        )
    );
drop policy if exists published_model_sources_insert on arex_agent.published_model_sources;
create policy published_model_sources_insert on arex_agent.published_model_sources
    for insert to arex_agent_runtime
    with check (
        scope = (select arex_agent.scope())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (
            select 1 from arex_agent.published_models m
            where m.model_id = published_model_sources.model_id and m.scope = published_model_sources.scope
              and m.owner_id = published_model_sources.owner_id
              and (m.owner_id = (select arex_agent.actor()) or (select arex_agent.access_level()) = 'admin_empresa')
        )
    );

grant select, insert, update on arex_agent.published_models to arex_agent_runtime;
grant select, insert on arex_agent.published_model_versions to arex_agent_runtime;
grant select, insert on arex_agent.published_model_artifacts to arex_agent_runtime;
grant select, insert on arex_agent.published_model_sources to arex_agent_runtime;

commit;