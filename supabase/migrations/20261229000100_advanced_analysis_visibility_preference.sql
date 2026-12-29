-- Preferencia personal para mostrar u ocultar módulos avanzados en la navegación.
alter table public.preferencias_apariencia
    add column if not exists advanced_analysis_visible boolean not null default false;