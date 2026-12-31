begin read only;
set local statement_timeout = '6s';
set local role arex_agent_runtime;
set local search_path = arex_space, pg_catalog;
-- Sin identidad ni empresa. Validar resolución de columnas, permisos y RLS.
select s.name,s.category,s.description,s.trash_until,s.current_version,s.created_at,s.updated_at,
       v.info-'dtype_manifest'-'semantic_sha256',v.number,v.bytes,v.state,v.created_at
from sources s join versions v on s.id=v.source_id
where s.owner_id is null and s.company_id is null and not s.removing limit 0;
select coalesce(q.assigned+q.extra,s.initial_bytes),t.used,t.reserved,t.all_used,t.all_reserved,
       s.warning,s.critical,s.capacity,s.history,s.trash_days
from settings s cross join totals(null::uuid) t left join quotas q on q.company_id is null limit 0;
select owner_id,company_id,module,source_id,version,transformations,last_accessed from active_sources limit 0;
select current_user='arex_agent_runtime' and (select count(*) from settings)=1
   and (select array_agg(relname::text order by relname collate "C") =
        array['active_sources','events','orphans','plans','quotas','settings','sources','versions']
        and bool_and(relrowsecurity and row_security_active(oid))
        from pg_class where relnamespace='arex_space'::regnamespace and relkind='r')
   and exists (select from pg_policy where polrelid='active_sources'::regclass and polcmd='*'
               and (current_user::regrole)::oid=any(polroles) and polqual is not null and polwithcheck is not null)
   and not has_table_privilege('anon','active_sources','SELECT,INSERT,UPDATE,DELETE')
   and not has_table_privilege('authenticated','active_sources','SELECT,INSERT,UPDATE,DELETE')
   and (select bool_and(has_table_privilege(current_user, tbl, priv))
        from (values ('sources'),('versions'),('active_sources')) t(tbl)
        cross join (values ('SELECT'),('INSERT'),('UPDATE'),('DELETE')) p(priv))
   and has_table_privilege(current_user,'events','INSERT')
   and has_function_privilege(current_user,'metrics()','EXECUTE')
   and has_function_privilege(current_user,'companies()','EXECUTE')
   and has_function_privilege(current_user,'admin()','EXECUTE')
   and has_function_privilege(current_user,'totals(uuid)','EXECUTE')
   and has_function_privilege(current_user,'arex_agent.access_level()','EXECUTE')
   as space_ready;
rollback;
