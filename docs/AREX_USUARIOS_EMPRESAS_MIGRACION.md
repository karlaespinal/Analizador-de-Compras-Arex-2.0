# Migración manual de bloqueo en membresías de empresa

Archivo: `supabase/migrations/20261218000100_company_membership_blocked_users.sql`.

## Alcance y efecto

La migración reemplaza únicamente `public.administrar_miembro_empresa(uuid, text, text, boolean)`. No crea ni altera tablas, datos existentes, políticas RLS o empresas. Las verificaciones nuevas impiden que una cuenta administradora bloqueada gestione membresías y que una cuenta destino bloqueada reciba una membresía activa; se mantienen la sesión autenticada obligatoria, el control `es_admin_empresa`, la lista permitida de roles empresariales, la exigencia de correo confirmado, el upsert de membresía y la protección del último administrador activo. El bloqueo por empresa serializa las modificaciones concurrentes mediante `FOR UPDATE` sobre la fila de `public.empresas`.

La función sigue siendo `SECURITY DEFINER` con `search_path = ''` y cualifica los objetos de aplicación. Al final se revoca `EXECUTE` a `PUBLIC` y `anon` y se concede a `authenticated`. No se asigna ni modifica ningún usuario al aplicar el archivo; el cambio afecta las llamadas futuras a la función.

## Permisos requeridos

`CREATE OR REPLACE FUNCTION` requiere ejecutar la migración como propietario de la función existente (o un rol administrativo con autoridad equivalente); en Supabase, usar el SQL Editor del proyecto correcto con el rol de migración autorizado, habitualmente `postgres`. El rol también debe poder consultar las tablas/funciones referenciadas y modificar el ACL de la función. La aplicación no debe ejecutarse con credenciales `anon`, `authenticated` ni con el login de runtime.

## Aplicación manual autorizada

1. Confirma con el responsable que el proyecto de Supabase seleccionado es el entorno autorizado y que hay una ventana/aprobación para cambiar la RPC.
2. Revisa el archivo indicado en este repositorio y ejecuta su contenido completo en el SQL Editor de ese proyecto. El archivo incluye `BEGIN`/`COMMIT`; no uses una credencial del frontend ni ejecutes `supabase db push` desde esta guía.
3. Comprueba la definición y el ACL con consultas de solo lectura y registra la aplicación en el procedimiento de migraciones del proyecto:

   ```sql
   select pg_get_functiondef(
       'public.administrar_miembro_empresa(uuid,text,text,boolean)'::regprocedure
   );

   select p.proowner::regrole as owner, p.prosecdef, p.proconfig, p.proacl
   from pg_proc p
   where p.oid = 'public.administrar_miembro_empresa(uuid,text,text,boolean)'::regprocedure;
   ```

   Confirma `SECURITY DEFINER`, `search_path=`, `authenticated` con `EXECUTE` y ausencia de `PUBLIC`/`anon` en el ACL.
4. Verifica desde una cuenta de pruebas que una membresía confirmada permitida puede administrarse y que una cuenta bloqueada no puede activarse. No pruebes modificando usuarios o empresas reales.

La revisión de esta guía no aplica la migración ni se conecta a Supabase. Si se ejecuta manualmente desde SQL Editor, asegúrate de que la historia de migraciones del proyecto quede sincronizada según el proceso del equipo.

## Reversión

No hay cambios de esquema ni una conversión de datos que deshacer. Para restaurar el comportamiento anterior, un administrador autorizado debe volver a ejecutar la definición previa de la misma función que aparece en `supabase/migrations/20261126000100_auth_multiempresa.sql` (sección `administrar_miembro_empresa`) y sus permisos `REVOKE`/`GRANT` de esa migración. Esto retira las verificaciones nuevas de cuentas bloqueadas; por ello, no se recomienda revertir salvo que exista una necesidad operativa y se haya evaluado ese impacto. La reversión también debe registrarse en el historial de migraciones del proyecto.