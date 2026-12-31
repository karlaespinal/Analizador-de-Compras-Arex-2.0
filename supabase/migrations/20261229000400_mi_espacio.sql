-- Private schema only. Apply after the AREX identity and company migrations.
begin;
create schema arex_space;
revoke all on schema arex_space from public;
do $$ begin
 if not exists (select from pg_roles where rolname='arex_space_maintenance') then
   create role arex_space_maintenance nologin noinherit nobypassrls;
 end if;
end $$;
grant usage on schema arex_space to arex_agent_runtime, arex_space_maintenance;
create table arex_space.settings (
 singleton boolean primary key default true check(singleton),
 capacity bigint not null default 100000000000 check(capacity>0),
 initial_bytes bigint not null default 1000000000 check(initial_bytes>0),
 warning int not null default 80 check(warning between 1 and 98),
 critical int not null default 95 check(critical>warning and critical<100),
 history int not null default 5 check(history between 1 and 5),
 trash_days int not null default 7 check(trash_days between 1 and 365),
 last_scan timestamptz, anomalies int not null default 0
);
insert into arex_space.settings default values;
create table arex_space.plans(
 code text primary key, bytes bigint not null check(bytes>0)
);
insert into arex_space.plans values ('initial',1000000000),('5GB',5000000000),
 ('10GB',10000000000),('25GB',25000000000),('100GB',100000000000);
create table arex_space.quotas(
 company_id uuid primary key references public.empresas(id),
 plan text not null default 'initial' references arex_space.plans(code),
 assigned bigint not null check(assigned>0), extra bigint not null default 0 check(extra>=0),
 subscription text not null default 'active', valid_from timestamptz default now(), valid_until timestamptz
);
create table arex_space.sources(
 id uuid primary key, owner_id uuid not null, company_id uuid not null,
 name text not null check(length(name) between 1 and 120),
 category text not null, description text not null, current_version int not null default 0,
 created_at timestamptz not null default now(), updated_at timestamptz not null default now(),
 trash_until timestamptz, removing boolean not null default false,
 unique(id,owner_id,company_id)
);
create index sources_scope on arex_space.sources(company_id,owner_id,updated_at desc);
create table arex_space.versions(
 id uuid primary key, source_id uuid not null, owner_id uuid not null, company_id uuid not null,
 request_id uuid not null, fingerprint text not null, number int not null,
 state text not null check(state in ('reserved','ready','deleting','failed','damaged')),
 bytes bigint not null check(bytes>0), info jsonb not null,
 created_at timestamptz not null default now(), touched timestamptz not null default now(),
 unique(owner_id,company_id,request_id), unique(source_id,number),
 foreign key(source_id,owner_id,company_id) references arex_space.sources(id,owner_id,company_id)
);
create index versions_scope on arex_space.versions(company_id,owner_id,state);
create unique index one_upload on arex_space.versions(source_id) where state='reserved';
create table arex_space.events(
 id bigint generated always as identity primary key, actor uuid not null, company_id uuid,
 operation text not null, resource uuid, at timestamptz not null default now(), adjustment jsonb
);
create table arex_space.orphans(
 object_key text primary key, bytes bigint not null check(bytes>=0), detected timestamptz default now()
);
create function arex_space.admin() returns boolean language sql stable security definer set search_path='' as $$
 select exists(select from arex_admin.owner_account a join auth.users u on u.id=a.user_id
 join public.perfiles p on p.usuario_id=u.id join public.roles r on r.id=p.rol_global_id
 where u.id=arex_agent.actor() and lower(u.email)=a.verified_email and u.email_confirmed_at is not null
 and u.deleted_at is null and (u.banned_until is null or u.banned_until<=now())
 and r.codigo='superadmin_arex' and r.alcance='global')
$$;
create function arex_space.member(o uuid,c uuid) returns boolean language sql stable security definer set search_path='' as $$
 select o=arex_agent.actor() and 'company:'||c::text=arex_agent.scope()
 and exists (select from public.empresa_usuarios m join auth.users u on u.id=m.usuario_id
 join public.roles r on r.id=m.rol_id and r.alcance='empresa'
 where m.usuario_id=o and m.empresa_id=c and m.activo and u.deleted_at is null
 and (u.banned_until is null or u.banned_until<=now()))
$$;
-- Only anonymous byte totals are needed to reserve space, never other owners' names or object keys.
create function arex_space.totals(c uuid) returns table(used numeric,reserved numeric,all_used numeric,all_reserved numeric)
language sql stable security definer set search_path='' as $$
 select coalesce(sum(bytes) filter(where company_id=c and state<>'reserved'),0),
 coalesce(sum(bytes) filter(where company_id=c and state='reserved'),0),
 coalesce(sum(bytes) filter(where state<>'reserved'),0)+(select coalesce(sum(bytes),0) from arex_space.orphans),
 coalesce(sum(bytes) filter(where state='reserved'),0)
 from arex_space.versions having arex_space.member(arex_agent.actor(),c) or arex_space.admin()
$$;
create function arex_space.companies() returns table(company_id uuid) language sql stable security definer set search_path='' as $$
 select id from public.empresas where arex_space.admin()
$$;
-- Administrative view deliberately excludes filenames, object references, data and provenance.
create function arex_space.metrics() returns table(company_id uuid,owner_id uuid,used bigint,reserved bigint,
 sources bigint,versions bigint,failures bigint) language sql stable security definer set search_path='' as $$
 select v.company_id,v.owner_id,coalesce(sum(v.bytes) filter(where v.state<>'reserved'),0)::bigint,
 coalesce(sum(v.bytes) filter(where v.state='reserved'),0)::bigint,
 count(distinct v.source_id) filter(where v.state in ('ready','damaged')),
 count(*) filter(where v.state in ('ready','damaged')),count(*) filter(where v.state in ('failed','damaged','deleting'))
 from arex_space.versions v where arex_space.admin() group by v.company_id,v.owner_id
$$;
revoke all on all functions in schema arex_space from public;
grant execute on all functions in schema arex_space to arex_agent_runtime;
do $$ declare t text; begin
 foreach t in array array['settings','plans','quotas','sources','versions','events','orphans'] loop
  execute format('alter table arex_space.%I enable row level security',t);
  execute format('create policy maintenance on arex_space.%I to arex_space_maintenance using(true) with check(true)',t);
 end loop;
 foreach t in array array['sources','versions'] loop
  execute format('create policy own on arex_space.%I to arex_agent_runtime using(arex_space.member(owner_id,company_id)) with check(arex_space.member(owner_id,company_id))',t);
 end loop;
end $$;
create policy config_read on arex_space.settings for select to arex_agent_runtime using(true);
create policy config_write on arex_space.settings for update to arex_agent_runtime using(arex_space.admin());
create policy plans_read on arex_space.plans for select to arex_agent_runtime using(true);
create policy quota_read on arex_space.quotas for select to arex_agent_runtime using(arex_space.member(arex_agent.actor(),company_id));
create policy quota_admin on arex_space.quotas to arex_agent_runtime using(arex_space.admin()) with check(arex_space.admin());
create policy event_write on arex_space.events for insert to arex_agent_runtime with check(actor=arex_agent.actor()
 and (arex_space.member(actor,company_id) or arex_space.admin()));
create policy event_admin on arex_space.events for select to arex_agent_runtime using(arex_space.admin());
grant select,update on arex_space.settings to arex_agent_runtime,arex_space_maintenance;
grant select on arex_space.plans to arex_agent_runtime;
grant select,insert,update on arex_space.quotas to arex_agent_runtime;
grant select,insert,update,delete on arex_space.sources,arex_space.versions to arex_agent_runtime,arex_space_maintenance;
grant select,insert on arex_space.events to arex_agent_runtime,arex_space_maintenance;
grant select,insert,update,delete on arex_space.orphans to arex_space_maintenance;
commit;
