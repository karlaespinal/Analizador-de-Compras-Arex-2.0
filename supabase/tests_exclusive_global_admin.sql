-- Synthetic fixture for a disposable EMPTY PostgreSQL database only. Never run on Supabase.
\set ON_ERROR_STOP on
create role supabase_auth_admin;
create role anon;
set client_min_messages = warning;
create role authenticated;
create schema auth;
create table auth.users(id uuid primary key,email text,raw_user_meta_data jsonb, email_confirmed_at timestamptz,
    created_at timestamptz default now(),last_sign_in_at timestamptz,banned_until timestamptz,deleted_at timestamptz);
create function auth.uid() returns uuid stable language sql as $$select nullif(current_setting('test.uid',true),'')::uuid$$;
create function auth.jwt() returns jsonb stable language sql as $$select '{}'::jsonb$$;
grant usage on schema auth to authenticated;
\ir migrations/20261126000100_auth_multiempresa.sql
\ir migrations/20261201000100_panel_control_superadmin.sql
\ir migrations/20261211000100_contexto_incluye_bloqueo.sql
insert into auth.users(id,email,email_confirmed_at,raw_user_meta_data) values
('00000000-0000-4000-8000-000000000001','owner@example.invalid',now(),'{}'),
('00000000-0000-4000-8000-000000000002','other@example.invalid',now(),'{"company_name":"Red","country":"MX"}'),
('00000000-0000-4000-8000-000000000003','third@example.invalid',now(),'{"company_name":"Blue","country":"MX"}');
set test.uid='00000000-0000-4000-8000-000000000001';
update public.perfiles set rol_global_id=(select id from public.roles where codigo='superadmin_arex') where usuario_id=auth.uid();
\ir migrations/20261229000200_exclusive_global_admin.sql
insert into auth.users(id,email) values ('00000000-0000-4000-8000-000000000004','new@example.invalid');
set role authenticated;
do $$begin
 assert public.es_superadministrador();
 assert jsonb_array_length(public.arex_directorio_global())=4;
 assert jsonb_array_length(public.obtener_contexto_usuario()->'empresas')=2;
 assert public.arex_directorio_global()->0->>'email'='new@example.invalid';
 assert (select count(*) from public.empresas)=2;
end$$;
reset role;
set test.uid='00000000-0000-4000-8000-000000000002';
update public.perfiles set rol_global_id=(select id from public.roles where codigo='superadmin_arex') where usuario_id=auth.uid();
set role authenticated;
do $$begin
 assert not public.es_superadministrador();
 assert jsonb_array_length(public.obtener_contexto_usuario()->'empresas')=0;
 assert jsonb_array_length(public.obtener_contexto_usuario()->'membresias')=1;
 assert (select count(*) from public.empresas)=1;
 begin perform public.arex_directorio_global(); raise exception 'directory leaked'; exception when insufficient_privilege then null; end;
 begin perform public.panel_control_listar_usuarios(); raise exception 'old directory leaked'; exception when insufficient_privilege then null; end;
 begin perform public.panel_control_validar_cambio_bloqueo(auth.uid(),true); raise exception 'block leaked'; exception when insufficient_privilege then null; end;
end$$;
reset role;
set test.uid='00000000-0000-4000-8000-000000000001';
update auth.users set email='changed@example.invalid' where id=auth.uid();
do $$begin assert not public.es_superadministrador(); end$$;
update auth.users set email='owner@example.invalid',banned_until=now()+interval '1 day' where id=auth.uid();
do $$begin assert not public.es_superadministrador(); end$$;
select 'RLS OK';
