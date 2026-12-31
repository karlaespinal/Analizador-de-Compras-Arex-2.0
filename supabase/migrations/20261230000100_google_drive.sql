-- Private Drive links. File contents only enter Mi Espacio on an explicit save.
begin;
create schema arex_drive;
revoke all on schema arex_drive from public, anon, authenticated;
grant usage on schema arex_drive to arex_agent_runtime;

create table arex_drive.connections (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    company_id uuid not null references public.empresas(id) on delete cascade,
    credentials bytea not null,
    created_at timestamptz not null default now(),
    unique(owner_id,company_id),
    unique(id,owner_id,company_id)
);
create table arex_drive.sources (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null,
    company_id uuid not null,
    connection_id uuid not null,
    file_id text not null,
    name text not null,
    sheet text not null default '',
    selection text not null default '',
    header_row int not null check(header_row between 1 and 50),
    refresh_minutes int not null default 5 check(refresh_minutes in (0,1,5,15,60)),
    columns_json jsonb not null,
    mapping jsonb not null default '{}',
    dashboard jsonb,
    version text not null,
    checked_at timestamptz not null default now(),
    unique(connection_id,file_id,sheet,selection,header_row),
    unique(id,owner_id,company_id),
    foreign key(connection_id,owner_id,company_id) references arex_drive.connections(id,owner_id,company_id) on delete cascade
);
create table arex_drive.sync_history (
    id uuid primary key default gen_random_uuid(),
    source_id uuid not null,
    owner_id uuid not null,
    company_id uuid not null,
    checked_at timestamptz not null default now(),
    status text not null check(status in ('opened','changed','failed')),
    version text,
    foreign key(source_id,owner_id,company_id) references arex_drive.sources(id,owner_id,company_id) on delete cascade
);
create index drive_history_recent on arex_drive.sync_history(source_id,checked_at desc);
do $$
declare t text;
begin
    foreach t in array array['connections','sources','sync_history'] loop
        execute format('alter table arex_drive.%I enable row level security',t);
        execute format('create policy private_source on arex_drive.%I to arex_agent_runtime
            using (arex_space.member(owner_id,company_id))
            with check (arex_space.member(owner_id,company_id))',t);
        execute format('grant select,insert,update,delete on arex_drive.%I to arex_agent_runtime',t);
    end loop;
end $$;
commit;
