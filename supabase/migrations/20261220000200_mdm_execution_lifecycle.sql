-- AREX MDM: estado persistente de ejecuciones controladas.
begin;

alter table arex_agent.mdm_runs
    add column if not exists stage text not null default 'completed',
    add column if not exists progress double precision not null default 1 check (progress >= 0 and progress <= 1),
    add column if not exists processed_count bigint not null default 0 check (processed_count >= 0),
    add column if not exists total_count bigint check (total_count is null or total_count >= 0),
    add column if not exists execution_state jsonb not null default '{}'::jsonb check (jsonb_typeof(execution_state) = 'object'),
    add column if not exists error jsonb check (error is null or jsonb_typeof(error) = 'object'),
    add column if not exists cancel_reason text,
    add column if not exists started_at timestamptz,
    add column if not exists finished_at timestamptz,
    add column if not exists heartbeat_at timestamptz not null default now(),
    add column if not exists worker_instance text not null default 'legacy';

alter table arex_agent.mdm_runs drop constraint if exists mdm_runs_status_check;
alter table arex_agent.mdm_runs add constraint mdm_runs_status_check
    check (status in ('pending', 'running', 'cancellation_requested', 'cancelled', 'completed', 'stale', 'failed'));

create unique index if not exists mdm_runs_one_active_per_domain_idx
    on arex_agent.mdm_runs(project_id, domain_id)
    where status in ('pending', 'running', 'cancellation_requested');

create index if not exists mdm_runs_recovery_idx
    on arex_agent.mdm_runs(project_id, domain_id, heartbeat_at)
    where status in ('pending', 'running', 'cancellation_requested');

create table if not exists arex_agent.mdm_record_fingerprints (
    project_id uuid not null,
    domain_id uuid not null,
    source_id uuid not null,
    record_key text not null,
    record_fingerprint text not null check (record_fingerprint ~ '^[0-9a-f]{64}$'),
    source_revision text not null,
    last_run_id uuid not null,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    updated_at timestamptz not null default now(),
    primary key (project_id, domain_id, source_id, record_key),
    foreign key (project_id, domain_id) references arex_agent.mdm_domains(project_id, domain_id) on delete cascade,
    foreign key (project_id, domain_id, last_run_id)
        references arex_agent.mdm_runs(project_id, domain_id, run_id) on delete cascade
);

create index if not exists mdm_record_fingerprints_run_idx
    on arex_agent.mdm_record_fingerprints(project_id, domain_id, last_run_id);

alter table arex_agent.mdm_record_fingerprints enable row level security;
drop policy if exists mdm_record_fingerprints_read on arex_agent.mdm_record_fingerprints;
create policy mdm_record_fingerprints_read on arex_agent.mdm_record_fingerprints
    for select to arex_agent_runtime using (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) is not null
        and exists (
            select 1 from arex_agent.consolidation_projects p
            where p.id = project_id and p.scope = (select arex_agent.scope())
              and p.owner_id = (select arex_agent.actor())
        )
    );
drop policy if exists mdm_record_fingerprints_manage on arex_agent.mdm_record_fingerprints;
create policy mdm_record_fingerprints_manage on arex_agent.mdm_record_fingerprints
    for all to arex_agent_runtime using (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (
            select 1 from arex_agent.consolidation_projects p
            where p.id = project_id and p.scope = (select arex_agent.scope())
              and p.owner_id = (select arex_agent.actor())
        )
    ) with check (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (
            select 1 from arex_agent.consolidation_projects p
            where p.id = project_id and p.scope = (select arex_agent.scope())
              and p.owner_id = (select arex_agent.actor())
        )
        and exists (
            select 1 from arex_agent.consolidation_sources s
            where s.project_id = mdm_record_fingerprints.project_id
              and s.source_id = mdm_record_fingerprints.source_id
        )
    );
grant select, insert, update, delete on arex_agent.mdm_record_fingerprints to arex_agent_runtime;

drop policy if exists mdm_runs_manage on arex_agent.mdm_runs;
create policy mdm_runs_manage on arex_agent.mdm_runs
    for all to arex_agent_runtime using (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id = mdm_runs.project_id and p.scope = (select arex_agent.scope())
                      and p.owner_id = (select arex_agent.actor()))
    ) with check (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and created_by = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id = mdm_runs.project_id and p.scope = (select arex_agent.scope())
                      and p.owner_id = (select arex_agent.actor()))
    );

drop policy if exists mdm_candidates_manage on arex_agent.mdm_candidates;
create policy mdm_candidates_manage on arex_agent.mdm_candidates
    for all to arex_agent_runtime using (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id = mdm_candidates.project_id and p.scope = (select arex_agent.scope())
                      and p.owner_id = (select arex_agent.actor()))
    ) with check (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id = mdm_candidates.project_id and p.scope = (select arex_agent.scope())
                      and p.owner_id = (select arex_agent.actor()))
        and exists (select 1 from arex_agent.consolidation_sources s
                    where s.project_id = mdm_candidates.project_id and s.source_id = mdm_candidates.left_source_id)
        and exists (select 1 from arex_agent.consolidation_sources s
                    where s.project_id = mdm_candidates.project_id and s.source_id = mdm_candidates.right_source_id)
    );

drop policy if exists mdm_golden_members_manage on arex_agent.mdm_golden_members;
create policy mdm_golden_members_manage on arex_agent.mdm_golden_members
    for all to arex_agent_runtime using (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id = mdm_golden_members.project_id and p.scope = (select arex_agent.scope())
                      and p.owner_id = (select arex_agent.actor()))
    ) with check (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id = mdm_golden_members.project_id and p.scope = (select arex_agent.scope())
                      and p.owner_id = (select arex_agent.actor()))
        and exists (select 1 from arex_agent.consolidation_sources s
                    where s.project_id = mdm_golden_members.project_id and s.source_id = mdm_golden_members.source_id)
    );

drop policy if exists mdm_relations_manage on arex_agent.mdm_relations;
create policy mdm_relations_manage on arex_agent.mdm_relations
    for all to arex_agent_runtime using (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id = mdm_relations.project_id and p.scope = (select arex_agent.scope())
                      and p.owner_id = (select arex_agent.actor()))
    ) with check (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id = mdm_relations.project_id and p.scope = (select arex_agent.scope())
                      and p.owner_id = (select arex_agent.actor()))
        and created_by = (select arex_agent.actor())
        and not exists (select 1 from arex_agent.consolidation_sources s
                        where s.source_id in (mdm_relations.left_source_id,mdm_relations.right_source_id)
                          and s.project_id<>mdm_relations.project_id)
        and (status = 'review' or (
            exists (select 1 from arex_agent.consolidation_sources s
                    where s.project_id = mdm_relations.project_id and s.source_id = mdm_relations.left_source_id)
            and exists (select 1 from arex_agent.consolidation_sources s
                        where s.project_id = mdm_relations.project_id and s.source_id = mdm_relations.right_source_id)
        ))
    );

drop policy if exists mdm_dictionary_entries_manage on arex_agent.mdm_dictionary_entries;
create policy mdm_dictionary_entries_manage on arex_agent.mdm_dictionary_entries
    for all to arex_agent_runtime using (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id = mdm_dictionary_entries.project_id and p.scope = (select arex_agent.scope())
                      and p.owner_id = (select arex_agent.actor()))
    ) with check (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and created_by = (select arex_agent.actor()) and updated_by = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id = mdm_dictionary_entries.project_id and p.scope = (select arex_agent.scope())
                      and p.owner_id = (select arex_agent.actor()))
    );

drop policy if exists mdm_publications_manage on arex_agent.mdm_publications;
create policy mdm_publications_manage on arex_agent.mdm_publications
    for all to arex_agent_runtime using (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id = mdm_publications.project_id and p.scope = (select arex_agent.scope())
                      and p.owner_id = (select arex_agent.actor()))
    ) with check (
        scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor())
        and (select arex_agent.access_level()) in ('personal', 'admin_empresa', 'analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id = mdm_publications.project_id and p.scope = (select arex_agent.scope())
                      and p.owner_id = (select arex_agent.actor()))
        and not exists (select 1 from arex_agent.consolidation_sources s
                        where s.source_id=mdm_publications.source_id
                          and s.project_id<>mdm_publications.project_id)
        and (not is_current or exists (select 1 from arex_agent.consolidation_sources s
                    where s.project_id = mdm_publications.project_id and s.source_id = mdm_publications.source_id))
    );

-- No hay endpoint para eliminar dominios; evita que un DELETE directo borre en cascada la auditoría.
revoke delete on arex_agent.mdm_domains from arex_agent_runtime;

commit;