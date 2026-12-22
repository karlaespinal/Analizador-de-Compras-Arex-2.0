-- AREX MDM: estado normalizado por proyecto, con RLS y auditoría append-only.
begin;

create table if not exists arex_agent.mdm_domains (
    project_id uuid not null references arex_agent.consolidation_projects(id) on delete cascade,
    domain_id uuid not null,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    definition jsonb not null check (jsonb_typeof(definition) = 'object'),
    revision bigint not null default 1 check (revision > 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    primary key (project_id, domain_id)
);

create table if not exists arex_agent.mdm_runs (
    project_id uuid not null,
    domain_id uuid not null,
    run_id uuid not null,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    domain_revision bigint not null check (domain_revision > 0),
    algorithm_version text not null,
    source_fingerprints jsonb not null check (jsonb_typeof(source_fingerprints) = 'object'),
    metrics jsonb not null check (jsonb_typeof(metrics) = 'object'),
    status text not null check (status in ('completed', 'stale', 'failed')),
    created_by uuid not null references auth.users(id),
    created_at timestamptz not null default now(),
    primary key (project_id, run_id),
    unique (project_id, domain_id, run_id),
    foreign key (project_id, domain_id) references arex_agent.mdm_domains(project_id, domain_id) on delete cascade
);

create index if not exists mdm_runs_domain_created_idx
    on arex_agent.mdm_runs(project_id, domain_id, created_at desc);

create table if not exists arex_agent.mdm_candidates (
    project_id uuid not null,
    domain_id uuid not null,
    run_id uuid not null,
    candidate_id uuid not null,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    left_source_id uuid not null,
    left_record_key text not null,
    right_source_id uuid not null,
    right_record_key text not null,
    score double precision not null check (score >= 0 and score <= 1),
    status text not null check (status in ('pending', 'blocked', 'confirmed', 'rejected', 'related', 'deferred')),
    payload jsonb not null check (jsonb_typeof(payload) = 'object'),
    decision jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    primary key (project_id, candidate_id),
    unique (project_id, run_id, left_source_id, left_record_key, right_source_id, right_record_key),
    foreign key (project_id, domain_id, run_id) references arex_agent.mdm_runs(project_id, domain_id, run_id) on delete cascade,
    foreign key (project_id, domain_id) references arex_agent.mdm_domains(project_id, domain_id) on delete cascade
);

create index if not exists mdm_candidates_review_idx
    on arex_agent.mdm_candidates(project_id, domain_id, run_id, status, score desc, created_at);

create table if not exists arex_agent.mdm_golden_records (
    project_id uuid not null,
    domain_id uuid not null,
    master_id uuid not null,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    attributes jsonb not null check (jsonb_typeof(attributes) = 'object'),
    overrides jsonb not null default '{}'::jsonb check (jsonb_typeof(overrides) = 'object'),
    conflicts jsonb not null default '[]'::jsonb check (jsonb_typeof(conflicts) = 'array'),
    status text not null default 'active' check (status in ('active', 'conflict', 'retired')),
    revision bigint not null default 1 check (revision > 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    primary key (project_id, master_id),
    unique (project_id, domain_id, master_id),
    foreign key (project_id, domain_id) references arex_agent.mdm_domains(project_id, domain_id) on delete cascade
);

create index if not exists mdm_golden_domain_updated_idx
    on arex_agent.mdm_golden_records(project_id, domain_id, updated_at desc);

create table if not exists arex_agent.mdm_golden_members (
    project_id uuid not null,
    domain_id uuid not null,
    master_id uuid not null,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    source_id uuid not null,
    record_key text not null,
    source_fingerprint text not null,
    record_data jsonb not null check (jsonb_typeof(record_data) = 'object'),
    normalized_data jsonb not null check (jsonb_typeof(normalized_data) = 'object'),
    created_at timestamptz not null default now(),
    primary key (project_id, domain_id, source_id, record_key),
    foreign key (project_id, domain_id, master_id) references arex_agent.mdm_golden_records(project_id, domain_id, master_id) on delete cascade,
    foreign key (project_id, domain_id) references arex_agent.mdm_domains(project_id, domain_id) on delete cascade
);

create index if not exists mdm_golden_members_master_idx
    on arex_agent.mdm_golden_members(project_id, master_id);

create table if not exists arex_agent.mdm_relations (
    project_id uuid not null,
    domain_id uuid not null,
    relation_id uuid not null,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    relation_type text not null check (relation_type in ('alias', 'equivalent', 'oem_reference', 'substitution', 'compatible')),
    directed boolean not null default false,
    left_source_id uuid not null,
    left_record_key text not null,
    right_source_id uuid not null,
    right_record_key text not null,
    conditions jsonb not null default '{}'::jsonb check (jsonb_typeof(conditions) = 'object'),
    evidence jsonb not null default '{}'::jsonb check (jsonb_typeof(evidence) = 'object'),
    status text not null default 'confirmed' check (status in ('confirmed', 'rejected', 'review')),
    created_by uuid not null references auth.users(id),
    created_at timestamptz not null default now(),
    primary key (project_id, relation_id),
    foreign key (project_id, domain_id) references arex_agent.mdm_domains(project_id, domain_id) on delete cascade
);

create index if not exists mdm_relations_lookup_idx
    on arex_agent.mdm_relations(project_id, domain_id, relation_type, status);

create table if not exists arex_agent.mdm_dictionary_entries (
    project_id uuid not null,
    domain_id uuid not null,
    entry_id uuid not null,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    attribute_id text not null,
    original_value text not null,
    normalized_value text not null,
    equivalence_type text not null,
    evidence text not null default '',
    status text not null default 'active' check (status in ('active', 'inactive', 'review')),
    revision bigint not null default 1 check (revision > 0),
    created_by uuid not null references auth.users(id),
    updated_by uuid not null references auth.users(id),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    primary key (project_id, entry_id),
    unique (project_id, domain_id, attribute_id, original_value, equivalence_type),
    foreign key (project_id, domain_id) references arex_agent.mdm_domains(project_id, domain_id) on delete cascade
);

create index if not exists mdm_dictionary_normalized_idx
    on arex_agent.mdm_dictionary_entries(project_id, domain_id, attribute_id, normalized_value);

create table if not exists arex_agent.mdm_audit (
    audit_id bigint generated always as identity primary key,
    project_id uuid not null,
    domain_id uuid not null,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    actor_id uuid not null references auth.users(id),
    action text not null,
    subject_id text not null,
    details jsonb not null default '{}'::jsonb check (jsonb_typeof(details) = 'object'),
    created_at timestamptz not null default now(),
    foreign key (project_id, domain_id) references arex_agent.mdm_domains(project_id, domain_id) on delete cascade
);

create index if not exists mdm_audit_project_idx
    on arex_agent.mdm_audit(project_id, domain_id, audit_id desc);

create table if not exists arex_agent.mdm_publications (
    project_id uuid not null,
    domain_id uuid not null,
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    source_id uuid not null,
    domain_revision bigint not null,
    master_count integer not null check (master_count >= 0),
    semantic_sha256 text not null,
    is_current boolean not null default true,
    revision bigint not null default 1 check (revision > 0),
    updated_at timestamptz not null default now(),
    primary key (project_id, domain_id),
    foreign key (project_id, domain_id) references arex_agent.mdm_domains(project_id, domain_id) on delete cascade
);

do $$
declare
    table_name text;
begin
    foreach table_name in array array[
        'mdm_domains', 'mdm_runs', 'mdm_candidates', 'mdm_golden_records',
        'mdm_golden_members', 'mdm_relations', 'mdm_dictionary_entries',
        'mdm_audit', 'mdm_publications'
    ] loop
        execute format('alter table arex_agent.%I enable row level security', table_name);
        execute format('drop policy if exists %I on arex_agent.%I', table_name || '_read', table_name);
        execute format(
            'create policy %I on arex_agent.%I for select to arex_agent_runtime using '
            || '(scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor()) '
            || 'and (select arex_agent.access_level()) is not null '
            || 'and exists (select 1 from arex_agent.consolidation_projects p '
            || 'where p.id = project_id and p.scope = (select arex_agent.scope()) '
            || 'and p.owner_id = (select arex_agent.actor())))',
            table_name || '_read', table_name
        );
        execute format('drop policy if exists %I on arex_agent.%I', table_name || '_manage', table_name);
        if table_name <> 'mdm_audit' then
            execute format(
                'create policy %I on arex_agent.%I for all to arex_agent_runtime using '
                || '(scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor()) '
                || 'and (select arex_agent.access_level()) in (''personal'', ''admin_empresa'', ''analista'') '
                || 'and exists (select 1 from arex_agent.consolidation_projects p '
                || 'where p.id = project_id and p.scope = (select arex_agent.scope()) '
                || 'and p.owner_id = (select arex_agent.actor()))) with check '
                || '(scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor()) '
                || 'and (select arex_agent.access_level()) in (''personal'', ''admin_empresa'', ''analista'') '
                || 'and exists (select 1 from arex_agent.consolidation_projects p '
                || 'where p.id = project_id and p.scope = (select arex_agent.scope()) '
                || 'and p.owner_id = (select arex_agent.actor())))',
                table_name || '_manage', table_name
            );
        else
            execute format(
                'create policy %I on arex_agent.%I for insert to arex_agent_runtime with check '
                || '(scope = (select arex_agent.scope()) and owner_id = (select arex_agent.actor()) '
                || 'and actor_id = (select arex_agent.actor()) '
                || 'and (select arex_agent.access_level()) in (''personal'', ''admin_empresa'', ''analista'') '
                || 'and exists (select 1 from arex_agent.consolidation_projects p '
                || 'where p.id = project_id and p.scope = (select arex_agent.scope()) '
                || 'and p.owner_id = (select arex_agent.actor())))',
                table_name || '_manage', table_name
            );
        end if;
    end loop;
end $$;

grant select, insert, update, delete on arex_agent.mdm_domains to arex_agent_runtime;
grant select, insert, update on arex_agent.mdm_runs to arex_agent_runtime;
grant select, insert, update on arex_agent.mdm_candidates to arex_agent_runtime;
grant select, insert, update, delete on arex_agent.mdm_golden_records to arex_agent_runtime;
grant select, insert, update, delete on arex_agent.mdm_golden_members to arex_agent_runtime;
grant select, insert, update, delete on arex_agent.mdm_relations to arex_agent_runtime;
grant select, insert, update, delete on arex_agent.mdm_dictionary_entries to arex_agent_runtime;
grant select, insert on arex_agent.mdm_audit to arex_agent_runtime;
grant usage, select on sequence arex_agent.mdm_audit_audit_id_seq to arex_agent_runtime;
grant select, insert, update on arex_agent.mdm_publications to arex_agent_runtime;

commit;