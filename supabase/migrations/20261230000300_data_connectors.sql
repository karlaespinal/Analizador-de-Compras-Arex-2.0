-- Additive extension. Keep the private Drive tables and all existing links.
begin;
alter table arex_drive.connections
    add column provider text not null default 'google',
    add column status text not null default 'connected' check(status in ('connected','expired')),
    add column external_id text,
    add column account_label text,
    add column granted_scope text not null default 'https://www.googleapis.com/auth/drive.file',
    add column expires_at timestamptz,
    add column last_used_at timestamptz,
    add column generation bigint not null default 1;

alter table arex_drive.sources
    add column native boolean not null default false,
    add column first_row int not null default 1 check(first_row between 1 and 250000),
    add column last_row int check(last_row between first_row and 250000),
    add column revision bigint not null default 1,
    add column transformations jsonb not null default '[]',
    alter column refresh_minutes set default 0;
do $$
declare old_key name;
begin
    select conname into strict old_key from pg_constraint
    where conrelid='arex_drive.sources'::regclass and contype='u'
      and pg_get_constraintdef(oid)='UNIQUE (connection_id, file_id, sheet, selection, header_row)';
    execute format('alter table arex_drive.sources drop constraint %I',old_key);
end $$;
create unique index drive_selection on arex_drive.sources
    (connection_id,file_id,sheet,selection,header_row,first_row,coalesce(last_row,0));

create table arex_drive.oauth_states (
    owner_id uuid not null references auth.users(id) on delete cascade,
    company_id uuid not null references public.empresas(id) on delete cascade,
    state_hash bytea not null unique,
    session_hash bytea not null,
    verifier bytea not null,
    reply bytea,
    expires_at timestamptz not null default now()+interval '5 minutes',
    primary key(owner_id,company_id)
);
create table arex_drive.audit_events (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null references auth.users(id) on delete cascade,
    company_id uuid not null references public.empresas(id) on delete cascade,
    provider text not null default 'google',
    event text not null check(event in ('started','denied','connected','renewed','expired','revoked',
        'picker','inspected','previewed','imported','linked','opened','changed','configured','unlinked','failed')),
    source_id uuid,
    occurred_at timestamptz not null default now()
);
create index connector_actor_events on arex_drive.audit_events(owner_id,company_id,occurred_at desc);
do $$
declare t text;
begin
    foreach t in array array['oauth_states','audit_events'] loop
        execute format('revoke all on arex_drive.%I from public, anon, authenticated',t);
        execute format('alter table arex_drive.%I enable row level security',t);
        execute format('create policy scoped_connector on arex_drive.%I to arex_agent_runtime
            using (arex_space.member(owner_id,company_id))
            with check (arex_space.member(owner_id,company_id))',t);
    end loop;
end $$;
grant select,insert,update,delete on arex_drive.oauth_states to arex_agent_runtime;
grant select,insert on arex_drive.audit_events to arex_agent_runtime;
commit;
