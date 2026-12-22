-- AREX Dashboard Intelligence: configuración persistente sin duplicar resultados.
begin;

create table if not exists arex_agent.dashboard_saved_definitions (
    dashboard_id uuid primary key default gen_random_uuid(),
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    company_id uuid references public.empresas(id) on delete cascade,
    model_id uuid not null,
    model_owner_id uuid not null,
    model_version integer not null check (model_version > 0),
    snapshot_sha256 text not null check (snapshot_sha256 ~ '^[0-9a-f]{64}$'),
    name text not null check (length(btrim(name)) between 1 and 120),
    definition jsonb not null check (
        jsonb_typeof(definition) = 'object'
        and jsonb_typeof(definition->'widgets') = 'array'
        and pg_column_size(definition) <= 262144
    ),
    revision bigint not null default 1 check (revision > 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (
        (company_id is null and scope = 'user:' || owner_id::text)
        or (company_id is not null and scope = 'company:' || company_id::text)
    ),
    foreign key (model_id, model_version, scope, model_owner_id)
        references arex_agent.published_model_versions(model_id, version, scope, owner_id)
        on delete cascade
);

create index if not exists dashboard_saved_scope_updated_idx
    on arex_agent.dashboard_saved_definitions(scope, updated_at desc, dashboard_id);
create index if not exists dashboard_saved_model_version_idx
    on arex_agent.dashboard_saved_definitions(scope, model_id, model_version, updated_at desc);

alter table arex_agent.dashboard_saved_definitions enable row level security;

drop policy if exists dashboard_saved_read on arex_agent.dashboard_saved_definitions;
create policy dashboard_saved_read on arex_agent.dashboard_saved_definitions
    for select to arex_agent_runtime
    using (
        scope = (select arex_agent.scope())
        and (select arex_agent.access_level()) is not null
    );

drop policy if exists dashboard_saved_insert on arex_agent.dashboard_saved_definitions;
create policy dashboard_saved_insert on arex_agent.dashboard_saved_definitions
    for insert to arex_agent_runtime
    with check (
        scope = (select arex_agent.scope())
        and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (
            select 1 from arex_agent.published_models m
            where m.model_id = dashboard_saved_definitions.model_id
              and m.scope = dashboard_saved_definitions.scope
              and m.owner_id = dashboard_saved_definitions.model_owner_id
              and m.status in ('published', 'stale')
        )
    );

drop policy if exists dashboard_saved_update on arex_agent.dashboard_saved_definitions;
create policy dashboard_saved_update on arex_agent.dashboard_saved_definitions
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
        and exists (
            select 1 from arex_agent.published_models m
            where m.model_id = dashboard_saved_definitions.model_id
              and m.scope = dashboard_saved_definitions.scope
              and m.owner_id = dashboard_saved_definitions.model_owner_id
              and m.status in ('published', 'stale')
        )
    );

drop policy if exists dashboard_saved_delete on arex_agent.dashboard_saved_definitions;
create policy dashboard_saved_delete on arex_agent.dashboard_saved_definitions
    for delete to arex_agent_runtime
    using (
        scope = (select arex_agent.scope())
        and (owner_id = (select arex_agent.actor()) or (select arex_agent.access_level()) = 'admin_empresa')
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
    );

grant select, insert, update, delete on arex_agent.dashboard_saved_definitions to arex_agent_runtime;

commit;