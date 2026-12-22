-- Esquema privado para FastAPI. No publicar en PostgREST.
begin;
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'arex_agent_runtime') then
    create role arex_agent_runtime nologin noinherit nobypassrls;
  end if;
end $$;
create schema arex_agent;
revoke all on schema arex_agent from public, anon, authenticated;
grant usage on schema arex_agent to arex_agent_runtime;

create function arex_agent.actor() returns uuid language sql stable
set search_path = '' as $$
  select nullif(current_setting('arex.actor', true), '')::uuid
$$;
create function arex_agent.scope() returns text language sql stable
set search_path = '' as $$
  select current_setting('arex.scope', true)
$$;

-- La identidad proviene de Supabase Auth en FastAPI. Volver a comprobar el rol en cada transacción.
create function arex_agent.access_level() returns text language sql stable security definer
set search_path = '' as $$
  select case
    when arex_agent.scope() = 'user:' || u.id::text then 'personal'
    else (select r.codigo from public.empresa_usuarios eu join public.roles r on r.id = eu.rol_id
          where eu.usuario_id = u.id and eu.activo and 'company:' || eu.empresa_id::text = arex_agent.scope())
    end
  from auth.users u where u.id = arex_agent.actor()
    and (u.banned_until is null or u.banned_until <= statement_timestamp())
$$;
revoke all on all functions in schema arex_agent from public, anon, authenticated;
grant execute on all functions in schema arex_agent to arex_agent_runtime;

create table arex_agent.capabilities (
  scope text primary key,
  options jsonb not null check (jsonb_typeof(options) = 'object'),
  revision bigint not null default 1 check (revision > 0),
  changed_by uuid not null,
  changed_at timestamptz not null default now()
);
create table arex_agent.events (
  id bigint generated always as identity primary key,
  scope text not null,
  actor uuid not null,
  recorded_at timestamptz not null default clock_timestamp(),
  event jsonb not null check (jsonb_typeof(event) = 'object')
);
create index events_recent on arex_agent.events(scope, actor, id desc);
-- Una propuesta solo puede consumir una versión del resultado, incluso en procesos distintos.
create table arex_agent.commits (
  scope text not null,
  actor uuid not null,
  target text not null,
  version bigint not null check (version >= 0),
  operation_id text not null,
  applied_at timestamptz not null default clock_timestamp(),
  primary key(scope, actor, target, version),
  unique(scope, actor, operation_id)
);
alter table arex_agent.capabilities enable row level security;
alter table arex_agent.events enable row level security;
alter table arex_agent.commits enable row level security;
create policy capabilities_read on arex_agent.capabilities for select to arex_agent_runtime
  using (scope = (select arex_agent.scope()) and (select arex_agent.access_level()) is not null);
create policy capabilities_manage on arex_agent.capabilities for all to arex_agent_runtime
  using (scope = (select arex_agent.scope()) and (select arex_agent.access_level()) in ('personal','admin_empresa'))
  with check (scope = (select arex_agent.scope()) and changed_by = (select arex_agent.actor())
              and (select arex_agent.access_level()) in ('personal','admin_empresa'));
create policy own_events on arex_agent.events to arex_agent_runtime
  using (scope = (select arex_agent.scope()) and actor = (select arex_agent.actor())
         and (select arex_agent.access_level()) is not null);
create policy own_commits on arex_agent.commits to arex_agent_runtime
  using (scope = (select arex_agent.scope()) and actor = (select arex_agent.actor())
         and (select arex_agent.access_level()) in ('personal','admin_empresa','analista'));
grant select, insert, update on arex_agent.capabilities to arex_agent_runtime;
grant select, insert on arex_agent.events, arex_agent.commits to arex_agent_runtime;
commit;
