select current_setting('transaction_read_only') as read_only,
    to_regclass('supabase_migrations.schema_migrations') is not null as history_present,
    to_regclass('public.preferencias_apariencia') is not null as appearance,
    to_regprocedure('arex_agent.access_level()') is not null as access_function,
    (select count(*) from pg_class where relnamespace = to_regnamespace('arex_agent') and relkind = 'r') as private_tables,
    (select count(*) from pg_class where relnamespace = to_regnamespace('arex_agent') and relkind = 'r'
        and (not relrowsecurity or has_table_privilege('anon',oid,'SELECT,INSERT,UPDATE,DELETE')
             or has_table_privilege('authenticated',oid,'SELECT,INSERT,UPDATE,DELETE'))) as unsafe_private_tables,
    (select count(*) from pg_policies where schemaname = 'arex_agent'
        and tablename in ('consolidation_projects','consolidation_sources','consolidation_relationships',
                          'consolidation_indicator_drafts')
        and roles = array['arex_agent_runtime']::name[]
        and position('actor()' in qual) > 0 and position('scope()' in qual) > 0
        and (cmd = 'SELECT' or (cmd = 'ALL' and position('analista' in with_check) > 0
             and position('admin_empresa' in with_check) > 0))) as consolidation_policies,
    coalesce((select relrowsecurity and has_table_privilege('authenticated',oid,'SELECT')
        and has_column_privilege('authenticated',oid,'policy_version','INSERT')
        and not has_column_privilege('authenticated',oid,'user_id','INSERT')
        and not has_column_privilege('authenticated',oid,'accepted_at','INSERT')
        and not has_table_privilege('authenticated',oid,'INSERT,UPDATE,DELETE')
        and not has_table_privilege('anon',oid,'SELECT,INSERT,UPDATE,DELETE')
        from pg_class where oid = to_regclass('public.user_privacy_acceptances')),false) as privacy_grants,
    coalesce((select not prosecdef and has_function_privilege('authenticated',oid,'EXECUTE')
        and not has_function_privilege('anon',oid,'EXECUTE')
        from pg_proc where oid = to_regprocedure('public.accept_arex_privacy(text)')),false) as privacy_rpc,
    exists(select 1 from pg_db_role_setting s cross join lateral unnest(s.setconfig) c
        where s.setrole = 'authenticator'::regrole and s.setdatabase in
        (0,(select oid from pg_database where datname = current_database()))
        and c = 'pgrst.db_pre_request=arex_privacy.require_acceptance') as privacy_hook,
    exists(select 1 from pg_proc where oid = to_regprocedure('arex_privacy.require_acceptance()')
        and position('arex_usuario_actual_bloqueado()' in prosrc) > 0) as blocked_guard
