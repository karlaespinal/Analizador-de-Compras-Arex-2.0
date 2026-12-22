-- Persistencia privada de proyectos de Consolidación para el runtime FastAPI.
begin;

create table if not exists arex_agent.consolidation_projects (
    id uuid primary key,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    company_id uuid references public.empresas(id) on delete cascade,
    metadata jsonb not null check (jsonb_typeof(metadata) = 'object'),
    revision bigint not null default 1 check (revision > 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (
        (company_id is null and scope = 'user:' || owner_id::text)
        or (company_id is not null and scope = 'company:' || company_id::text)
    )
);

create index if not exists consolidation_projects_owner_idx
    on arex_agent.consolidation_projects(scope, owner_id, updated_at desc);

create table if not exists arex_agent.consolidation_sources (
    source_id uuid primary key,
    project_id uuid not null references arex_agent.consolidation_projects(id) on delete cascade,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    metadata jsonb not null check (jsonb_typeof(metadata) = 'object'),
    artifact bytea not null check (octet_length(artifact) <= 67108864),
    created_at timestamptz not null default now(),
    unique(project_id, source_id)
);

create index if not exists consolidation_sources_project_idx
    on arex_agent.consolidation_sources(project_id, scope, created_at);

create table if not exists arex_agent.consolidation_relationships (
    relationship_id uuid not null,
    project_id uuid not null references arex_agent.consolidation_projects(id) on delete cascade,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    definition jsonb not null check (jsonb_typeof(definition) = 'object'),
    created_at timestamptz not null default now(),
    primary key(project_id, relationship_id)
);

create index if not exists consolidation_relationships_project_idx
    on arex_agent.consolidation_relationships(project_id, scope);

alter table arex_agent.consolidation_projects enable row level security;
alter table arex_agent.consolidation_sources enable row level security;
alter table arex_agent.consolidation_relationships enable row level security;

drop policy if exists consolidation_projects_owner on arex_agent.consolidation_projects;
drop policy if exists consolidation_projects_read on arex_agent.consolidation_projects;
create policy consolidation_projects_read on arex_agent.consolidation_projects
    for select to arex_agent_runtime
    using (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) is not null
    );

drop policy if exists consolidation_projects_manage on arex_agent.consolidation_projects;
create policy consolidation_projects_manage on arex_agent.consolidation_projects
    for all to arex_agent_runtime
    using (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
    )
    with check (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
    );

drop policy if exists consolidation_sources_owner on arex_agent.consolidation_sources;
drop policy if exists consolidation_sources_read on arex_agent.consolidation_sources;
create policy consolidation_sources_read on arex_agent.consolidation_sources
    for select to arex_agent_runtime
    using (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and exists (
            select 1 from arex_agent.consolidation_projects p
            where p.id = consolidation_sources.project_id
              and p.scope = (select arex_agent.scope())
              and p.owner_id = (select arex_agent.actor())
        )
    );

drop policy if exists consolidation_sources_manage on arex_agent.consolidation_sources;
create policy consolidation_sources_manage on arex_agent.consolidation_sources
    for all to arex_agent_runtime
    using (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (
            select 1 from arex_agent.consolidation_projects p
            where p.id = consolidation_sources.project_id
              and p.scope = (select arex_agent.scope())
              and p.owner_id = (select arex_agent.actor())
        )
    )
    with check (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (
            select 1 from arex_agent.consolidation_projects p
            where p.id = consolidation_sources.project_id
              and p.scope = (select arex_agent.scope())
              and p.owner_id = (select arex_agent.actor())
        )
    );

drop policy if exists consolidation_relationships_owner on arex_agent.consolidation_relationships;
drop policy if exists consolidation_relationships_read on arex_agent.consolidation_relationships;
create policy consolidation_relationships_read on arex_agent.consolidation_relationships
    for select to arex_agent_runtime
    using (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and exists (
            select 1 from arex_agent.consolidation_projects p
            where p.id = consolidation_relationships.project_id
              and p.scope = (select arex_agent.scope())
              and p.owner_id = (select arex_agent.actor())
        )
    );

drop policy if exists consolidation_relationships_manage on arex_agent.consolidation_relationships;
create policy consolidation_relationships_manage on arex_agent.consolidation_relationships
    for all to arex_agent_runtime
    using (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (
            select 1 from arex_agent.consolidation_projects p
            where p.id = consolidation_relationships.project_id
              and p.scope = (select arex_agent.scope())
              and p.owner_id = (select arex_agent.actor())
        )
    )
    with check (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (
            select 1 from arex_agent.consolidation_projects p
            where p.id = consolidation_relationships.project_id
              and p.scope = (select arex_agent.scope())
              and p.owner_id = (select arex_agent.actor())
        )
    );

grant select, insert, update, delete on arex_agent.consolidation_projects to arex_agent_runtime;
grant select, insert, update, delete on arex_agent.consolidation_sources to arex_agent_runtime;
grant select, insert, update, delete on arex_agent.consolidation_relationships to arex_agent_runtime;

commit;