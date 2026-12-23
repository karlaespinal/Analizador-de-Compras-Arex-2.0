begin;

-- El perfil y las membresías pueden cambiar. La aceptación sigue al usuario de Auth.
create table public.user_privacy_acceptances (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    policy_version text not null check (length(policy_version) between 1 and 40),
    accepted_at timestamptz not null default statement_timestamp(),
    unique (user_id, policy_version)
);
alter table public.user_privacy_acceptances enable row level security;
revoke all on public.user_privacy_acceptances from public, anon, authenticated;
grant select on public.user_privacy_acceptances to authenticated;
grant insert (policy_version) on public.user_privacy_acceptances to authenticated;

create policy privacy_read_self on public.user_privacy_acceptances
    for select to authenticated using (user_id = (select auth.uid()));
create policy privacy_record_self on public.user_privacy_acceptances
    for insert to authenticated with check (
        user_id = (select auth.uid()) and policy_version = '1.0'
        and not coalesce((auth.jwt() -> 'amr') @> '[{"method":"recovery"}]'::jsonb, false)
    );

-- La segunda sentencia ve la fila ganadora incluso con dos pestañas concurrentes.
create function public.accept_arex_privacy(p_version text)
returns table (user_id uuid, policy_version text, accepted_at timestamptz)
language plpgsql security invoker set search_path = ''
as $$
begin
    insert into public.user_privacy_acceptances (policy_version) values (p_version)
    on conflict do nothing;
    return query select a.user_id, a.policy_version, a.accepted_at
        from public.user_privacy_acceptances a
        where a.user_id = auth.uid() and a.policy_version = p_version;
end;
$$;
revoke all on function public.accept_arex_privacy(text) from public, anon;
grant execute on function public.accept_arex_privacy(text) to authenticated;
notify pgrst, 'reload schema';
commit;
