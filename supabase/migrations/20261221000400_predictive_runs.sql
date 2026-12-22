begin;
create table if not exists arex_agent.predictive_runs (
    run_id uuid primary key default gen_random_uuid(),
    scope text not null,
    owner_id uuid not null references auth.users(id) on delete cascade,
    model_id uuid not null,
    model_owner_id uuid not null,
    model_version integer not null check(model_version > 0),
    snapshot_sha256 text not null,
    created_at timestamptz not null default now(),
    status text not null check(status in ('ready','partial','abstained')),
    payload jsonb not null check(pg_column_size(payload)<=2097152 and jsonb_typeof(payload)='object'),
    foreign key(model_id,model_version,scope,model_owner_id)
      references arex_agent.published_model_versions(model_id,version,scope,owner_id) on delete cascade
);
create index if not exists predictive_scope_time on arex_agent.predictive_runs
    (scope,owner_id,model_id,model_version,created_at desc);
alter table arex_agent.predictive_runs enable row level security;
revoke all on arex_agent.predictive_runs from public, arex_agent_runtime;
grant select,insert on arex_agent.predictive_runs to arex_agent_runtime;
drop policy if exists predictive_select on arex_agent.predictive_runs;
create policy predictive_select on arex_agent.predictive_runs for select to arex_agent_runtime
using (owner_id=arex_agent.actor() and scope=arex_agent.scope() and arex_agent.access_level() is not null);
drop policy if exists predictive_insert on arex_agent.predictive_runs;
create policy predictive_insert on arex_agent.predictive_runs for insert to arex_agent_runtime
with check (owner_id=arex_agent.actor() and scope=arex_agent.scope()
  and arex_agent.access_level() in ('personal','admin_empresa','analista')
  and exists (select 1 from arex_agent.published_model_versions v
      join arex_agent.published_models m on m.model_id=v.model_id and m.scope=v.scope
      where v.model_id=predictive_runs.model_id and v.owner_id=predictive_runs.model_owner_id
        and v.version=predictive_runs.model_version and v.scope=predictive_runs.scope
        and v.snapshot_sha256=predictive_runs.snapshot_sha256 and m.status in ('published','stale')));
commit;
