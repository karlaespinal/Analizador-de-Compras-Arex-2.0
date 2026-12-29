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
('00000000-0000-4000-8000-000000000001','owner@example.invalid',now(),'{"company_name":"Home","country":"MX"}'),
('00000000-0000-4000-8000-000000000002','other@example.invalid',now(),'{"company_name":"Red","country":"MX"}'),
('00000000-0000-4000-8000-000000000003','third@example.invalid',now(),'{"company_name":"Blue","country":"MX"}');
set test.uid='00000000-0000-4000-8000-000000000001';
update public.perfiles set rol_global_id=(select id from public.roles where codigo='superadmin_arex') where usuario_id=auth.uid();
\ir migrations/20261229000200_exclusive_global_admin.sql
insert into auth.users(id,email) values ('00000000-0000-4000-8000-000000000004','new@example.invalid');
-- Before isolation the owner also had an analyst assignment in Red.
insert into public.empresa_usuarios(empresa_id,usuario_id,rol_id)
select e.id,auth.uid(),r.id from public.empresas e,public.roles r
where e.nombre='Red' and r.codigo='analista';
\ir migrations/20261229000300_single_company_isolation.sql
select set_config('test.red',id::text,false) from public.empresas where nombre='Red';
set role authenticated;
do $$declare red uuid := current_setting('test.red')::uuid;
begin
 assert public.es_superadministrador();
 assert jsonb_array_length(public.arex_directorio_global())=4;
 assert public.arex_directorio_global()->0->>'email'='new@example.invalid';
 assert not exists(select 1 from jsonb_array_elements(public.arex_directorio_global()) u where u->'memberships' <> '[]'::jsonb);
 assert not (public.panel_control_listar_usuarios() ? 'por_empresa');
 assert not (public.panel_control_listar_usuarios()->'usuarios'->0 ? 'empresa');
 assert jsonb_array_length(public.obtener_contexto_usuario()->'empresas')=0;
 assert jsonb_array_length(public.obtener_contexto_usuario()->'membresias')=1;
 assert (select count(*) from public.empresas)=1;
 assert (select nombre from public.empresas)='Home';
 assert (select count(*) from public.empresa_usuarios)=1;
 assert (select count(*) from public.perfiles)=1;
 assert not public.es_admin_empresa(red) and not public.es_miembro_empresa(red);
 update public.empresas set nombre='Should not change' where id=red;
 assert not found;
 begin perform public.administrar_miembro_empresa(red,'owner@example.invalid','analista',true);
 raise exception 'cross-company write'; exception when insufficient_privilege then null; end;
end$$;
reset role;
do $$begin
 assert exists(select 1 from public.empresa_usuarios where usuario_id=auth.uid() and not activo);
 begin update public.empresa_usuarios set activo=true where usuario_id=auth.uid() and not activo;
 raise exception 'duplicate active company'; exception when unique_violation then null; end;
end$$;
-- Registration after migration creates only one local administrator.
insert into auth.users(id,email,email_confirmed_at,raw_user_meta_data) values
('00000000-0000-4000-8000-000000000005','signup@example.invalid',now(),'{"company_name":"NewCo","country":"MX","role":"superadmin_arex"}');
set test.uid='00000000-0000-4000-8000-000000000005';
set role authenticated;
do $$begin
 assert not public.es_superadministrador();
 assert (select nombre from public.empresas)='NewCo';
 assert (select count(*) from public.empresa_usuarios)=1;
 assert (select count(*) from public.perfiles)=1;
 assert not public.es_miembro_empresa(current_setting('test.red')::uuid);
 begin perform public.arex_directorio_global(); raise exception 'new account global'; exception when insufficient_privilege then null; end;
end$$;
reset role;
set test.uid='00000000-0000-4000-8000-000000000004';
set role authenticated;
do $$begin
 assert not public.es_superadministrador();
 assert not exists(select 1 from public.empresas);
 assert jsonb_array_length(public.obtener_contexto_usuario()->'membresias')=0;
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
 assert (select count(*) from public.empresa_usuarios)=1;
 assert (select count(*) from public.perfiles)=1;
 begin perform public.administrar_miembro_empresa(current_setting('test.red')::uuid,'owner@example.invalid','analista',true);
 raise exception 'second company'; exception when check_violation then null; end;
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
