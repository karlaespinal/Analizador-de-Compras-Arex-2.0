-- The public repository must not contain the administrator's personal identifiers.
-- Pin the existing, verified global administrator once. Never enroll a new signup.
begin;
create schema arex_admin;
revoke all on schema arex_admin from public, anon, authenticated;
create table arex_admin.owner_account (
    singleton boolean primary key default true check (singleton),
    user_id uuid not null,
    verified_email text not null
);
revoke all on arex_admin.owner_account from public, anon, authenticated;

-- A second candidate aborts the transaction. A fresh, empty installation has no
-- global access until its operator explicitly provisions the private binding.
insert into arex_admin.owner_account (user_id, verified_email)
select u.id, lower(u.email)
from auth.users u
join public.perfiles p on p.usuario_id = u.id
join public.roles r on r.id = p.rol_global_id
where r.codigo = 'superadmin_arex' and r.alcance = 'global'
  and u.email_confirmed_at is not null and u.deleted_at is null
  and (u.banned_until is null or u.banned_until <= now());

create or replace function public.es_superadministrador()
returns boolean
language sql stable security definer set search_path = ''
as $$
    select exists (
        select 1 from arex_admin.owner_account a
        join auth.users u on u.id = a.user_id
        join public.perfiles p on p.usuario_id = u.id
        join public.roles r on r.id = p.rol_global_id
        where u.id = (select auth.uid()) and lower(u.email) = a.verified_email
          and u.email_confirmed_at is not null and u.deleted_at is null
          and (u.banned_until is null or u.banned_until <= now())
          and r.codigo = 'superadmin_arex' and r.alcance = 'global'
          and not coalesce(auth.jwt()->'amr' @> '[{"method":"recovery"}]'::jsonb, false)
    );
$$;
revoke all on function public.es_superadministrador() from public, anon;
grant execute on function public.es_superadministrador() to authenticated;

-- Preserve the context contract while suppressing ineffective global roles.
create or replace function public.obtener_contexto_usuario()
returns jsonb
language sql
stable
security invoker
set search_path = ''
as $$
    with contexto as (
        select
            r.id as rol_global_id,
            r.codigo as rol_global_codigo,
            r.nombre as rol_global_nombre
        from public.perfiles p
        left join public.roles r on r.id = p.rol_global_id
            and (r.codigo <> 'superadmin_arex' or (select public.es_superadministrador()))
        where p.usuario_id = (select auth.uid())
        limit 1
    ), membresias as (
        select coalesce(
            jsonb_agg(
                jsonb_build_object(
                    'empresa_id', eu.empresa_id,
                    'rol_id', eu.rol_id,
                    'activo', eu.activo,
                    'empresa', jsonb_build_object(
                        'id', e.id,
                        'nombre', e.nombre,
                        'nombre_comercial', e.nombre_comercial,
                        'pais', e.pais
                    ),
                    'rol', jsonb_build_object(
                        'id', r.id,
                        'codigo', r.codigo,
                        'nombre', r.nombre
                    )
                ) order by e.nombre, e.id
            ),
            '[]'::jsonb
        ) as filas
        from public.empresa_usuarios eu
        join public.empresas e on e.id = eu.empresa_id
        join public.roles r on r.id = eu.rol_id and r.alcance = 'empresa'
        where eu.usuario_id = (select auth.uid())
          and eu.activo
    ), empresas_visibles as (
        select coalesce(
            jsonb_agg(
                jsonb_build_object(
                    'id', e.id,
                    'nombre', e.nombre,
                    'nombre_comercial', e.nombre_comercial,
                    'pais', e.pais
                ) order by e.nombre, e.id
            ),
            '[]'::jsonb
        ) as filas
        from public.empresas e
        where (select c.rol_global_codigo from contexto c) = 'superadmin_arex'
    )
    select jsonb_build_object(
        'bloqueado', public.arex_usuario_actual_bloqueado(),
        'membresias', (select m.filas from membresias m),
        'rol_global', (
            select case
                when c.rol_global_id is null then null
                else jsonb_build_object(
                    'id', c.rol_global_id,
                    'codigo', c.rol_global_codigo,
                    'nombre', c.rol_global_nombre
                )
            end
            from contexto c
        ),
        'empresas', (select e.filas from empresas_visibles e)
    );
$$;

revoke all on function public.obtener_contexto_usuario() from public, anon;
grant execute on function public.obtener_contexto_usuario() to authenticated;

-- Include accounts with no company. Preserve the role/company pairing.
create function public.arex_directorio_global()
returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
begin
    if public.es_superadministrador() is not true then
        raise insufficient_privilege using message = 'Acceso global no autorizado.';
    end if;
    return (
        select coalesce(jsonb_agg(jsonb_build_object(
            'id', u.id, 'name', nullif(btrim(p.nombre_completo), ''),
            'email', u.email, 'registered_at', u.created_at,
            'last_sign_in_at', u.last_sign_in_at,
            'confirmed', u.email_confirmed_at is not null,
            'blocked', coalesce(u.banned_until > now(), false),
            'is_owner', u.id = auth.uid(),
            'memberships', (
                select coalesce(jsonb_agg(jsonb_build_object(
                    'company', coalesce(nullif(e.nombre_comercial, ''), e.nombre),
                    'role', r.nombre, 'active', eu.activo
                ) order by e.nombre, e.id), '[]'::jsonb)
                from public.empresa_usuarios eu
                join public.empresas e on e.id = eu.empresa_id
                join public.roles r on r.id = eu.rol_id and r.alcance = 'empresa'
                where eu.usuario_id = u.id
            )
        ) order by u.created_at desc, u.id), '[]'::jsonb)
        from auth.users u
        left join public.perfiles p on p.usuario_id = u.id
        where u.deleted_at is null
    );
end;
$$;
revoke all on function public.arex_directorio_global() from public, anon;
grant execute on function public.arex_directorio_global() to authenticated;
commit;
