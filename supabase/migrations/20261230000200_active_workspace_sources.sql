begin;
create table arex_space.active_sources(
 owner_id uuid not null, company_id uuid not null,
 module text not null check(module in ('shared','projected')),
 source_id uuid not null, version int not null check(version>0),
 transformations jsonb not null default '[]'::jsonb check(jsonb_typeof(transformations)='array'),
 created_at timestamptz not null default now(), updated_at timestamptz not null default now(),
 last_accessed timestamptz not null default now(),
 primary key(owner_id,company_id,module),
 foreign key(source_id,owner_id,company_id)
  references arex_space.sources(id,owner_id,company_id) on delete cascade,
 foreign key(source_id,version)
  references arex_space.versions(source_id,number) on delete cascade
);
alter table arex_space.active_sources enable row level security;
create policy maintenance on arex_space.active_sources to arex_space_maintenance using(true) with check(true);
create policy own on arex_space.active_sources to arex_agent_runtime
 using(arex_space.member(owner_id,company_id)) with check(arex_space.member(owner_id,company_id));
grant select,insert,update,delete on arex_space.active_sources to arex_agent_runtime,arex_space_maintenance;
commit;