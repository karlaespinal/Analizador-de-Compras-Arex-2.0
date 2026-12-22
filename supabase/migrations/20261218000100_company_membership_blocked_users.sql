begin;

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

commit;