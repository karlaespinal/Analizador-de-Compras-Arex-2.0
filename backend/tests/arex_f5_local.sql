-- Solo en el laboratorio descartable de desarrollo, tras arex_f4_local.sql.
begin;
create table arex_agent.project_dashboards (
    run_id uuid primary key references arex_agent.project_runs(id) on delete cascade,
    decision uuid not null unique,
    plan_hash text not null check (plan_hash ~ '^[0-9a-f]{64}$'),
    expires_at timestamptz not null,
    approved_at timestamptz,
    model_id uuid,
    snapshot_hash text,
    dashboard_id uuid unique,
    completed_at timestamptz,
    check ((model_id is null) = (snapshot_hash is null)),
    check ((model_id is null) = (approved_at is null)),
    check ((dashboard_id is null) = (completed_at is null)),
    check (dashboard_id is null or model_id is not null)
);
alter table arex_agent.project_dashboards enable row level security;
alter table arex_agent.project_dashboards force row level security;
revoke all on arex_agent.project_dashboards from public, anon, authenticated;
create policy own_dashboard_receipts on arex_agent.project_dashboards to arex_agent_runtime
    using (exists (select 1 from arex_agent.project_runs r where r.id=run_id and r.status='completed'))
    with check (exists (select 1 from arex_agent.project_runs r where r.id=run_id and r.status='completed'));
grant select,insert on arex_agent.project_dashboards to arex_agent_runtime;
grant update(decision,expires_at,approved_at,model_id,snapshot_hash,dashboard_id,completed_at)
    on arex_agent.project_dashboards to arex_agent_runtime;
commit;
