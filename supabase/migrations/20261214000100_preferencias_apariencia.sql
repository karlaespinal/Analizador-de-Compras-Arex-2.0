-- Preferencias de apariencia personales, aisladas por el usuario autenticado.
create table if not exists public.preferencias_apariencia (
    usuario_id uuid primary key references auth.users(id) on delete cascade,
    font_family text not null default 'Inter'
        check (font_family in ('Inter', 'Roboto', 'Open Sans', 'Lato', 'Nunito Sans', 'Source Sans 3', 'Arial', 'System Default')),
    base_size_px integer not null default 14
        check (base_size_px in (12, 13, 14, 15, 16, 18, 20)),
    updated_at timestamptz not null default now()
);

alter table public.preferencias_apariencia enable row level security;

drop policy if exists preferencias_apariencia_owner_all on public.preferencias_apariencia;
create policy preferencias_apariencia_owner_all on public.preferencias_apariencia
    for all to authenticated
    using (usuario_id = (select auth.uid()))
    with check (usuario_id = (select auth.uid()));

revoke all on table public.preferencias_apariencia from anon, authenticated;
grant select, insert, update on table public.preferencias_apariencia to authenticated;
