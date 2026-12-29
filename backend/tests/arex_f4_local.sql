-- Exclusivo del laboratorio descartable. Fuera del historial de migraciones.
begin;
create table arex_agent.project_runs (
    id uuid primary key,
    actor uuid not null,
    scope text not null,
    project_id uuid not null references arex_agent.consolidation_projects(id) on delete cascade,
    revision bigint not null check (revision > 0),
    request_id uuid not null,
    plan jsonb not null check (jsonb_typeof(plan) = 'object' and pg_column_size(plan) <= 32768),
    digest text not null,
    status text not null default 'queued' check (status in
        ('queued','running','waiting_key','waiting_permission','clarification','cancelled','failed','stale','completed')),
    step smallint not null default 0 check (step between 0 and 2),
    manifest text,
    attempt smallint not null default 0 check (attempt between 0 and 3),
    generation integer not null default 0,
    holder uuid,
    lease_until timestamptz,
    retry_at timestamptz,
    sequence integer not null default 0,
    created_at timestamptz not null default clock_timestamp(),
    changed_at timestamptz not null default clock_timestamp(),
    result jsonb,
    result_hash text,
    unique (actor, scope, project_id, request_id),
    check ((status='running') = (holder is not null) and (holder is null) = (lease_until is null)),
    check ((step=0) = (manifest is null)),
    check ((status='completed') = (step=2) and (step=2) = (result is not null)
           and (step=2) = (result_hash is not null)),
    check (result is null or pg_column_size(result) <= 1048576)
);
create index project_runs_recent on arex_agent.project_runs(actor,scope,project_id,created_at desc);
create table arex_agent.project_run_events (
    run_id uuid not null references arex_agent.project_runs(id) on delete cascade,
    sequence integer not null,
    step smallint not null,
    generation integer not null,
    code text not null check (code ~ '^[a-z_]{1,48}$'),
    recorded_at timestamptz not null default clock_timestamp(),
    primary key (run_id, sequence)
);
alter table arex_agent.project_runs enable row level security;
alter table arex_agent.project_runs force row level security;
alter table arex_agent.project_run_events enable row level security;
alter table arex_agent.project_run_events force row level security;
revoke all on arex_agent.project_runs, arex_agent.project_run_events from public, anon, authenticated;
create policy run_private on arex_agent.project_runs to arex_agent_runtime
    using (actor=(select arex_agent.actor()) and scope=(select arex_agent.scope())
        and (select arex_agent.access_level()) in ('personal','admin_empresa','analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id=project_id and p.owner_id=actor and p.scope=project_runs.scope))
    with check (actor=(select arex_agent.actor()) and scope=(select arex_agent.scope())
        and (select arex_agent.access_level()) in ('personal','admin_empresa','analista')
        and exists (select 1 from arex_agent.consolidation_projects p
                    where p.id=project_id and p.owner_id=actor and p.scope=project_runs.scope));
create policy event_private on arex_agent.project_run_events to arex_agent_runtime
    using (exists (select 1 from arex_agent.project_runs r where r.id=run_id))
    with check (exists (select 1 from arex_agent.project_runs r where r.id=run_id));
grant select, insert on arex_agent.project_runs, arex_agent.project_run_events to arex_agent_runtime;
grant update(status,step,manifest,attempt,generation,holder,lease_until,retry_at,sequence,changed_at,result,result_hash)
    on arex_agent.project_runs to arex_agent_runtime;
commit;
