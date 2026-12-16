begin;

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
        join public.roles r on r.id = eu.rol_id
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

commit;