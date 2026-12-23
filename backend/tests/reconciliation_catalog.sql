select current_setting('transaction_read_only') as ro,
       current_setting('server_version_num')::integer / 10000 as major,
       to_regnamespace('supabase_migrations') is not null as history_schema,
       to_regclass('supabase_migrations.schema_migrations') is not null as history,
       to_regnamespace('arex_privacy') is not null as privacy_schema,
       (select count(*) from pg_db_role_setting s cross join lateral unnest(s.setconfig) cfg
        where s.setrole in (0,'authenticator'::regrole)
          and s.setdatabase in (0,(select oid from pg_database where datname=current_database()))
          and split_part(cfg,'=',1)='pgrst.db_pre_request' and split_part(cfg,'=',2) != '') as hooks,
       (with targets as (
           select c.oid, n.nspname || '.' || c.relname as name, c.relrowsecurity, c.relforcerowsecurity
           from pg_class c join pg_namespace n on n.oid=c.relnamespace
           where c.relkind in ('r','p') and (n.nspname='arex_agent' or
             (n.nspname='public' and c.relname in ('roles','empresas','perfiles','empresa_usuarios','suscripciones',
                'preferencias_usuario','preferencias_apariencia','user_privacy_acceptances')))
       ), items as (
           select t.name as obj, 'columns' as kind, a.attnum::text as k,
                  jsonb_build_array(a.attname,format_type(a.atttypid,a.atttypmod),a.attnotnull,a.attidentity,
                                    a.attgenerated,pg_get_expr(d.adbin,d.adrelid)) as v
           from targets t join pg_attribute a on a.attrelid=t.oid
           left join pg_attrdef d on d.adrelid=t.oid and d.adnum=a.attnum
           where a.attnum>0 and not a.attisdropped
           union all
           select name,'constraints',conname,jsonb_build_array(pg_get_constraintdef(c.oid),convalidated)
           from targets t join pg_constraint c on c.conrelid=t.oid
           union all
           select name,'indexes',i.indexrelid::regclass::text,
                  jsonb_build_array(pg_get_indexdef(i.indexrelid),i.indisvalid,i.indisready)
           from targets t join pg_index i on i.indrelid=t.oid
           union all
           select name,'rls','flags',jsonb_build_array(relrowsecurity,relforcerowsecurity) from targets
           union all
           select name,'policies',p.polname,jsonb_build_array(p.polcmd,p.polpermissive,
                  (select array_agg(case when x=0 then 'public' else pg_get_userbyid(x) end order by 1)
                   from unnest(p.polroles) x),pg_get_expr(polqual,polrelid),pg_get_expr(polwithcheck,polrelid))
           from targets t join pg_policy p on p.polrelid=t.oid
           union all
           select name,'rights',r || ':' || perm,jsonb_build_array(has_table_privilege(r,t.oid,perm),
                  has_any_column_privilege(r,t.oid,perm))
           from targets t cross join unnest(array['anon','authenticated','arex_agent_runtime']) r
           cross join unnest(array['SELECT','INSERT','UPDATE','REFERENCES']) perm
           union all
           select name,'rights',r,jsonb_build_array(has_table_privilege(r,t.oid,'DELETE'),
                  has_table_privilege(r,t.oid,'TRUNCATE'),has_table_privilege(r,t.oid,'TRIGGER'))
           from targets t cross join unnest(array['anon','authenticated','arex_agent_runtime']) r
           union all
           select coalesce(t.name,'auth.users'),'triggers',g.tgname,jsonb_build_array(pg_get_triggerdef(g.oid),g.tgenabled)
           from pg_trigger g left join targets t on t.oid=g.tgrelid
           where not g.tgisinternal and (t.oid is not null or
             (g.tgrelid=to_regclass('auth.users') and g.tgname in ('arex_provisionar_usuario','arex_sincronizar_email_perfil')))
           union all
           select n.nspname || '.' || p.proname,'function',pg_get_function_identity_arguments(p.oid),
                 jsonb_build_array(replace(pg_get_functiondef(p.oid),chr(13),''),
                    has_function_privilege('anon',p.oid,'EXECUTE'),has_function_privilege('authenticated',p.oid,'EXECUTE'),
                    has_function_privilege('arex_agent_runtime',p.oid,'EXECUTE'))
           from pg_proc p join pg_namespace n on n.oid=p.pronamespace
           where p.prokind='f' and (n.nspname in ('arex_agent','arex_privacy') or
             (n.nspname='public' and p.proname in ('es_superadministrador','es_miembro_empresa','es_admin_empresa',
              'provisionar_usuario_arex','sincronizar_email_perfil_arex','administrar_miembro_empresa',
              'obtener_contexto_usuario','panel_control_listar_usuarios','panel_control_validar_cambio_bloqueo',
              'arex_usuario_actual_bloqueado','accept_arex_privacy')))
       )
       select jsonb_object_agg(label,signature) from (
           select obj || '/' || kind as label,
                  md5(jsonb_agg(jsonb_build_array(k,v) order by k collate "C")::text) as signature
           from items group by obj,kind
       ) grouped) as signatures
