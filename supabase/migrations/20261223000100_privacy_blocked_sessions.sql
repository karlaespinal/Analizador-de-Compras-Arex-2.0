-- Protege también los recibos cuando una cuenta ya autenticada se bloquea.
-- Requiere el control de privacidad de 20261222000200. No cambia el hook configurado.
begin;
do $$
begin
    if to_regprocedure('arex_privacy.require_acceptance()') is null
       or to_regprocedure('public.arex_usuario_actual_bloqueado()') is null then
        raise exception 'Faltan los controles previos de privacidad o de bloqueo.';
    end if;
end;
$$;

create or replace function arex_privacy.require_acceptance() returns void
language plpgsql security invoker set search_path = ''
as $$
begin
    if current_user <> 'authenticated' then return; end if;
    if auth.uid() is null
       or coalesce((auth.jwt() -> 'amr') @> '[{"method":"recovery"}]'::jsonb, false)
       or public.arex_usuario_actual_bloqueado() then
        raise insufficient_privilege using message = 'Sesión no autorizada.';
    end if;
    if current_setting('request.path', true) in ('/user_privacy_acceptances', '/rpc/accept_arex_privacy') then
        return;
    end if;
    if not exists (select 1 from public.user_privacy_acceptances
                   where user_id = auth.uid() and policy_version = '1.0') then
        raise insufficient_privilege using message = 'Aceptación de privacidad pendiente.';
    end if;
end;
$$;
revoke all on function arex_privacy.require_acceptance() from public;
grant execute on function arex_privacy.require_acceptance() to anon, authenticated, service_role;
commit;
