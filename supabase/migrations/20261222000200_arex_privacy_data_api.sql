-- Solo para una Data API dedicada a AREX. Aplicar después de desplegar el cliente compatible.
-- No reemplazar otro hook (incluidos los de configuración externa de PostgREST).
begin;
do $$
begin
    if exists (
        select 1 from pg_db_role_setting s cross join lateral unnest(s.setconfig) c
        where s.setrole in (0, 'authenticator'::regrole)
          and s.setdatabase in (0, (select oid from pg_database where datname = current_database()))
          and c like 'pgrst.db_pre_request=_%'
    ) then
        raise exception 'Ya existe db_pre_request. Revisar y componer ambos controles antes de desplegar.';
    end if;
end;
$$;

create schema arex_privacy;
revoke all on schema arex_privacy from public;
grant usage on schema arex_privacy to anon, authenticated, service_role;
create function arex_privacy.require_acceptance() returns void
language plpgsql security invoker set search_path = ''
as $$
begin
    if current_user <> 'authenticated' then return; end if;
    if current_setting('request.path', true) in ('/user_privacy_acceptances', '/rpc/accept_arex_privacy') then
        return;
    end if;
    if coalesce((auth.jwt() -> 'amr') @> '[{"method":"recovery"}]'::jsonb, false)
        or not exists (select 1 from public.user_privacy_acceptances
                       where user_id = auth.uid() and policy_version = '1.0') then
        raise insufficient_privilege using message = 'Aceptación de privacidad pendiente.';
    end if;
end;
$$;
revoke all on function arex_privacy.require_acceptance() from public;
grant execute on function arex_privacy.require_acceptance() to anon, authenticated, service_role;
alter role authenticator set pgrst.db_pre_request = 'arex_privacy.require_acceptance';
notify pgrst, 'reload config';
commit;
