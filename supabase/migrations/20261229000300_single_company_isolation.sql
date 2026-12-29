-- Registry privileges never grant tenant access. Keep membership history.
begin;
set local lock_timeout = '5s';
lock table public.empresa_usuarios in share row exclusive mode;

-- Retire only the verified owner's extra analyst membership if they also
-- administer the company they created. Unrelated conflicts abort at the index.
update public.empresa_usuarios m set activo = false, updated_at = now()
from arex_admin.owner_account a, public.empresas e, public.roles r
where m.usuario_id = a.user_id and m.activo and m.empresa_id = e.id
  and e.creada_por <> a.user_id and m.rol_id = r.id and r.codigo = 'analista'
  and (select count(*) from public.empresa_usuarios x where x.usuario_id = a.user_id and x.activo) = 2
  and exists (
    select 1 from public.empresa_usuarios x join public.empresas own on own.id = x.empresa_id
    join public.roles role on role.id = x.rol_id
    where x.usuario_id = a.user_id and x.activo and own.creada_por = a.user_id
      and role.codigo = 'admin_empresa'
  );

create unique index empresa_usuarios_una_activa
    on public.empresa_usuarios (usuario_id) where activo;

create or replace function public.es_miembro_empresa(p_empresa_id uuid)
returns boolean language sql stable security definer set search_path = ''
as $$
    select exists (
        select 1 from public.empresa_usuarios m
        join public.roles r on r.id = m.rol_id and r.alcance = 'empresa'
        join auth.users u on u.id = m.usuario_id
        where m.usuario_id = (select auth.uid()) and m.empresa_id = p_empresa_id
          and m.activo and u.deleted_at is null
          and (u.banned_until is null or u.banned_until <= now())
    );
$$;

create or replace function public.es_admin_empresa(p_empresa_id uuid)
returns boolean language sql stable security definer set search_path = ''
as $$
    select public.es_miembro_empresa(p_empresa_id) and exists (
        select 1 from public.empresa_usuarios m
        join public.roles r on r.id = m.rol_id
        where m.usuario_id = (select auth.uid()) and m.empresa_id = p_empresa_id
          and m.activo and r.codigo = 'admin_empresa' and r.alcance = 'empresa'
    );
$$;

-- Keep local inactive members manageable without exposing accounts active elsewhere.
create function arex_admin.visible_member(company_id uuid, member_id uuid)
returns boolean language sql stable security definer set search_path = ''
as $$
    select public.es_admin_empresa(company_id) and not exists (
        select 1 from public.empresa_usuarios m
        where m.usuario_id = member_id and m.activo and m.empresa_id <> company_id
    );
$$;
revoke all on function arex_admin.visible_member(uuid,uuid) from public, anon;
grant execute on function arex_admin.visible_member(uuid,uuid) to authenticated;

alter policy empresa_usuarios_member_read on public.empresa_usuarios using (
    (usuario_id = (select auth.uid()) and activo and public.es_miembro_empresa(empresa_id))
    or arex_admin.visible_member(empresa_id, usuario_id)
);
alter policy perfiles_member_read on public.perfiles using (
    usuario_id = (select auth.uid()) or exists (
        select 1 from public.empresa_usuarios m
        where m.usuario_id = perfiles.usuario_id and public.es_admin_empresa(m.empresa_id)
    )
);



create or replace function public.administrar_miembro_empresa(
    p_empresa_id uuid,
    p_email text,
    p_rol_codigo text,
    p_activo boolean default true
)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_usuario_id uuid;
    v_usuario_bloqueado boolean;
    v_rol_id uuid;
    v_rol_anterior text;
    v_admins_restantes integer;
begin
    if (select auth.uid()) is null then
        raise exception 'Se requiere una sesión autenticada.' using errcode = '42501';
    end if;
    if public.arex_usuario_actual_bloqueado() then
        raise exception 'La cuenta administradora está bloqueada.' using errcode = '42501';
    end if;
    if p_empresa_id is null or nullif(btrim(p_email), '') is null or p_rol_codigo is null then
        raise exception 'La operación de membresía no es válida.' using errcode = '22023';
    end if;

    perform 1 from public.empresas where id = p_empresa_id for update;
    if not public.es_admin_empresa(p_empresa_id) then
        raise exception 'No tienes permiso para administrar usuarios de esta empresa.' using errcode = '42501';
    end if;
    if p_rol_codigo not in ('admin_empresa', 'analista', 'usuario_estandar') then
        raise exception 'El rol solicitado no está permitido.' using errcode = '22023';
    end if;

    select u.id, coalesce(u.banned_until > pg_catalog.statement_timestamp(), false)
    into v_usuario_id, v_usuario_bloqueado
    from auth.users u
    where lower(u.email) = lower(btrim(p_email))
      and u.email_confirmed_at is not null;
    if v_usuario_id is null then
        raise exception 'No existe una cuenta confirmada para ese correo.' using errcode = 'P0002';
    end if;
    if v_usuario_bloqueado and coalesce(p_activo, true) then
        raise exception 'La cuenta destino está bloqueada y no puede recibir una membresía activa.' using errcode = '42501';
    end if;

    -- Never let an administrator assign another company's account, even as inactive.
    if exists (
        select 1 from public.empresa_usuarios m
        where m.usuario_id = v_usuario_id and m.empresa_id <> p_empresa_id
          and (m.activo or not exists (
              select 1 from public.empresa_usuarios own
              where own.usuario_id = v_usuario_id and own.empresa_id = p_empresa_id and own.activo
          ))
    ) then
        raise exception 'Cuenta no disponible para esta empresa.' using errcode = '23514';
    end if;

    select r.id into v_rol_id
    from public.roles r
    where r.codigo = p_rol_codigo and r.alcance = 'empresa';
    if v_rol_id is null then
        raise exception 'Rol de empresa inválido.' using errcode = '22023';
    end if;

    select r.codigo into v_rol_anterior
    from public.empresa_usuarios eu
    join public.roles r on r.id = eu.rol_id
    where eu.empresa_id = p_empresa_id and eu.usuario_id = v_usuario_id and eu.activo;

    if v_rol_anterior = 'admin_empresa' and (p_rol_codigo <> 'admin_empresa' or not coalesce(p_activo, true)) then
        select count(*) into v_admins_restantes
        from public.empresa_usuarios eu
        join public.roles r on r.id = eu.rol_id
        where eu.empresa_id = p_empresa_id
          and eu.activo
          and r.codigo = 'admin_empresa'
          and eu.usuario_id <> v_usuario_id;
        if v_admins_restantes = 0 then
            raise exception 'La empresa debe conservar al menos un administrador.' using errcode = '23514';
        end if;
    end if;

    insert into public.empresa_usuarios (empresa_id, usuario_id, rol_id, activo, creado_por)
    values (p_empresa_id, v_usuario_id, v_rol_id, coalesce(p_activo, true), (select auth.uid()))
    on conflict (empresa_id, usuario_id) do update
        set rol_id = excluded.rol_id,
            activo = excluded.activo,
            updated_at = pg_catalog.now();
    return v_usuario_id;
end;
$$;

revoke all on function public.administrar_miembro_empresa(uuid, text, text, boolean) from public, anon;
grant execute on function public.administrar_miembro_empresa(uuid, text, text, boolean) to authenticated;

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
        'empresas', '[]'::jsonb
    );
$$;

revoke all on function public.obtener_contexto_usuario() from public, anon;
grant execute on function public.obtener_contexto_usuario() to authenticated;

create or replace function public.arex_directorio_global()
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
            'memberships', '[]'::jsonb
        ) order by u.created_at desc, u.id), '[]'::jsonb)
        from auth.users u
        left join public.perfiles p on p.usuario_id = u.id
        where u.deleted_at is null
    );
end;
$$;
revoke all on function public.arex_directorio_global() from public, anon;
grant execute on function public.arex_directorio_global() to authenticated;
-- Compatibility for older clients. No tenant names, roles or per-company statistics.
create or replace function public.panel_control_listar_usuarios()
returns jsonb language sql stable security invoker set search_path = ''
as $$
    select jsonb_build_object(
        'totales', jsonb_build_object(
            'total', count(*),
            'activos', count(*) filter (where not (u->>'blocked')::boolean and (u->>'confirmed')::boolean),
            'bloqueados', count(*) filter (where (u->>'blocked')::boolean),
            'recientes', count(*) filter (where (u->>'last_sign_in_at')::timestamptz >= now() - interval '24 hours')
        ),
        'usuarios', coalesce(jsonb_agg(jsonb_build_object(
            'usuario_id', u->'id', 'nombre', u->'name', 'email', u->'email',
            'bloqueado', u->'blocked', 'ultimo_inicio_sesion', u->'last_sign_in_at',
            'estado', case when (u->>'blocked')::boolean then 'Bloqueado'
                           when (u->>'confirmed')::boolean then 'Activo' else 'Sin confirmar' end
        )), '[]'::jsonb)
    ) from jsonb_array_elements(public.arex_directorio_global()) as t(u);
$$;
commit;
