-- Borradores privados de KPIs para proyectos persistentes de Consolidación.
begin;

create table if not exists arex_agent.consolidation_indicator_drafts (
    draft_id uuid primary key default gen_random_uuid(),
    project_id uuid not null references arex_agent.consolidation_projects(id) on delete cascade,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    company_id uuid references public.empresas(id) on delete cascade,
    name text not null check (length(btrim(name)) between 1 and 120),
    project_revision bigint not null check (project_revision >= 0),
    definition jsonb not null check (
        case
            when jsonb_typeof(definition) = 'object'
                 and jsonb_typeof(definition->'items') = 'array'
            then jsonb_array_length(definition->'items') between 1 and 12
            else false
        end
    ),
    revision bigint not null default 1 check (revision > 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (
        (company_id is null and scope = 'user:' || owner_id::text)
        or (company_id is not null and scope = 'company:' || company_id::text)
    )
);

create index if not exists consolidation_indicator_drafts_project_idx
    on arex_agent.consolidation_indicator_drafts(project_id, scope, owner_id, updated_at desc);

alter table arex_agent.consolidation_indicator_drafts enable row level security;

drop policy if exists consolidation_indicator_drafts_read on arex_agent.consolidation_indicator_drafts;
create policy consolidation_indicator_drafts_read on arex_agent.consolidation_indicator_drafts
    for select to arex_agent_runtime
    using (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) is not null
        and exists (
            select 1 from arex_agent.consolidation_projects p
            where p.id = consolidation_indicator_drafts.project_id
              and p.scope = consolidation_indicator_drafts.scope
              and p.owner_id = consolidation_indicator_drafts.owner_id
              and p.company_id is not distinct from consolidation_indicator_drafts.company_id
        )
    );

drop policy if exists consolidation_indicator_drafts_manage on arex_agent.consolidation_indicator_drafts;
create policy consolidation_indicator_drafts_manage on arex_agent.consolidation_indicator_drafts
    for all to arex_agent_runtime
    using (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (
            select 1 from arex_agent.consolidation_projects p
            where p.id = consolidation_indicator_drafts.project_id
              and p.scope = consolidation_indicator_drafts.scope
              and p.owner_id = consolidation_indicator_drafts.owner_id
              and p.company_id is not distinct from consolidation_indicator_drafts.company_id
        )
    )
    with check (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (
            select 1 from arex_agent.consolidation_projects p
            where p.id = consolidation_indicator_drafts.project_id
              and p.scope = consolidation_indicator_drafts.scope
              and p.owner_id = consolidation_indicator_drafts.owner_id
              and p.company_id is not distinct from consolidation_indicator_drafts.company_id
        )
    );

grant select, insert, update, delete on arex_agent.consolidation_indicator_drafts to arex_agent_runtime;

commit;