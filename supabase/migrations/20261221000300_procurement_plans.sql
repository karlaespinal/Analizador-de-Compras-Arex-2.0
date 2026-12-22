begin;
create table if not exists arex_agent.procurement_plans (
    plan_id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    scope text not null,
    model_id uuid not null,
    model_owner_id uuid not null,
    model_version integer not null,
    snapshot_sha256 text not null,
    result_id text not null,
    revision integer not null check (revision >= 0),
    created_at timestamptz not null default now(),
    metadata jsonb not null,
    records jsonb not null check (jsonb_typeof(records)='array' and pg_column_size(records)<=16777216),
    unique(scope,owner_id,result_id,revision),
    foreign key(model_id,model_version,scope,model_owner_id)
      references arex_agent.published_model_versions(model_id,version,scope,owner_id) on delete cascade
);
create index if not exists procurement_plans_lookup
    on arex_agent.procurement_plans(scope,owner_id,model_id,created_at desc);
alter table arex_agent.procurement_plans enable row level security;
revoke all on arex_agent.procurement_plans from public, arex_agent_runtime;
grant select, insert on arex_agent.procurement_plans to arex_agent_runtime;
drop policy if exists plan_read on arex_agent.procurement_plans;
create policy plan_read on arex_agent.procurement_plans for select to arex_agent_runtime
using (owner_id=arex_agent.actor() and scope=arex_agent.scope() and arex_agent.access_level() is not null);
drop policy if exists plan_write on arex_agent.procurement_plans;
create policy plan_write on arex_agent.procurement_plans for insert to arex_agent_runtime
with check (owner_id=arex_agent.actor() and scope=arex_agent.scope()
    and arex_agent.access_level() in ('personal','admin_empresa','analista')
    and exists (select 1 from arex_agent.published_model_versions v
        join arex_agent.published_models m on m.model_id=v.model_id and m.scope=v.scope
        where v.model_id=procurement_plans.model_id and v.version=procurement_plans.model_version
          and v.scope=procurement_plans.scope and v.owner_id=procurement_plans.model_owner_id
          and v.snapshot_sha256=procurement_plans.snapshot_sha256 and m.status in ('published','stale')));
commit;
