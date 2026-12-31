-- Post-migration gate. Run with the restricted application login.
-- All five rows must return ready = true. No customer rows are read.
begin read only;
set local statement_timeout = '5s';
set local role arex_agent_runtime;
set local search_path = pg_catalog;
with expected(rel, cols, perms) as (values
    ('connections', array['id','owner_id','company_id','credentials','external_id','generation','status','account_label','last_used_at','expires_at'],array['SELECT','INSERT','UPDATE','DELETE']),
    ('sources', array['connection_id','revision','native','first_row','last_row','transformations','version'],array['SELECT','INSERT','UPDATE','DELETE']),
    ('oauth_states', array['state_hash','session_hash','verifier','reply','expires_at'],array['SELECT','INSERT','UPDATE','DELETE']),
    ('sync_history', array['source_id','version','status','checked_at'],array['SELECT','INSERT','DELETE']),
    ('audit_events', array['event','source_id','occurred_at'],array['SELECT','INSERT'])
)
select e.rel, coalesce(
    c.oid is not null and row_security_active(c.oid)
    and has_schema_privilege(current_user, n.oid, 'USAGE')
    and not has_schema_privilege('anon', n.oid, 'USAGE')
    and not has_schema_privilege('authenticated', n.oid, 'USAGE')
    and not has_table_privilege('authenticated',c.oid,'SELECT,INSERT,UPDATE,DELETE')
    and not has_table_privilege('anon',c.oid,'SELECT,INSERT,UPDATE,DELETE')
    and exists (select from pg_policy pol where pol.polrelid = c.oid and pol.polcmd = '*'
        and (current_user::regrole)::oid = any(pol.polroles))
    and not exists (select from unnest(e.perms) p where not has_table_privilege(c.oid,p))
    and not exists (select from unnest(e.cols || array['owner_id','company_id']) col
        where not exists (select from pg_attribute a where a.attrelid = c.oid
            and a.attname = col and a.attnum > 0 and not a.attisdropped))
    and (e.rel <> 'sources' or exists (select from pg_index i join pg_class ix on ix.oid = i.indexrelid
        where i.indrelid = c.oid and i.indisunique and i.indisvalid and ix.relname = 'drive_selection'))
    and (e.rel <> 'audit_events' or not has_table_privilege(c.oid,'UPDATE,DELETE')),
    false) as ready
from expected e
left join pg_namespace n on n.nspname = 'arex_drive'
left join pg_class c on c.relnamespace = n.oid and c.relname = e.rel and c.relkind = 'r'
order by e.rel;
rollback;
