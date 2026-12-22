# Verificación de persistencia PostgreSQL de Consolidación

## Estado verificado en el código y en este entorno

- La migración `20261217000200_consolidation_storage.sql` se aplicó en la instancia local aislada `supabase_db_agent-lab-20261217`; no se aplicó ni verificó en Supabase remoto.
- Consolidación comparte el pool de `backend.services.arex_agent.storage` y la variable `AREX_AGENT_DATABASE_URL`; no crea una conexión adicional.
- El backend conecta con el login indicado en el DSN y, dentro de cada transacción, ejecuta `SET LOCAL ROLE arex_agent_runtime`, configura `arex.actor` y `arex.scope` con duración local a la transacción y comprueba `arex_agent.access_level()`.
- La migración declara seis políticas RLS (lectura y administración para cada una de las tres tablas). Las políticas de escritura aplican predicados tanto `USING` como `WITH CHECK` sobre actor, scope y nivel de acceso. La conexión reciclada revierte transacciones no confirmadas; `SET LOCAL` y `set_config(..., true)` no deben persistir fuera de la transacción.
- Las pruebas unitarias neutralizan credenciales de `.env` y bloquean conexiones PostgreSQL. La integración exige opt-in, DSN dedicado, IDs explícitos y host loopback; rechaza cualquier DSN remoto para impedir escrituras accidentales en producción.

## Variables

| Variable | Dónde | Propósito |
|---|---|---|
| `SUPABASE_URL` | Existente | URL pública para autenticación de Supabase; no es una conexión SQL. |
| `SUPABASE_ANON_KEY` | Existente | Clave pública de autenticación; no concede persistencia PostgreSQL. |
| `AREX_AGENT_DATABASE_URL` | Secreto | DSN PostgreSQL con TLS; reutiliza el pool existente de AREX Agent. No copiar a frontend, logs, argumentos ni repositorio. |
| `AREX_AGENT_REQUIRE_DATABASE` | Variable de entorno, valor `1` | Modo fail-closed: si falta el DSN, el backend devuelve error explícito en lugar de tratar la persistencia como vacía/no configurada. |
| `AREX_CONSOLIDATION_TEST_DATABASE_URL` | Secreto del proceso de pruebas | DSN dedicado a una instancia PostgreSQL local en loopback. El fixture lo expone como `AREX_AGENT_DATABASE_URL` solo durante el test de integración marcado y rechaza hosts remotos. |

La aplicación de Consolidación no requiere otra URL de producción; las pruebas PostgreSQL opt-in usan el DSN separado de la tabla anterior. No usar `SUPABASE_SERVICE_ROLE_KEY`, un usuario superusuario ni `BYPASSRLS` como sustituto del contexto RLS. El login del DSN debe ser de servicio y de mínimo privilegio, tener `LOGIN`, no ser superusuario ni tener `BYPASSRLS`, y poder cambiar al rol `arex_agent_runtime`. El propio `arex_agent_runtime` permanece `NOLOGIN`.

## Activación en Cloudflare, sin despliegue

En el servicio de pruebas, abre **Workers & Pages → arex-analytics-test → Settings → Variables and Secrets** y comprueba solo los nombres, nunca copies sus valores a un informe:

1. Conserva `SUPABASE_URL` y `SUPABASE_ANON_KEY` actuales.
2. Si el mismo login PostgreSQL ya se usa para AREX Agent, reutiliza ese DSN; de lo contrario, pide al administrador de base de datos un login dedicado de mínimo privilegio con membresía `SET ROLE` a `arex_agent_runtime`.
3. Añade `AREX_AGENT_DATABASE_URL` como **secret**, no como texto plano.
4. Añade `AREX_AGENT_REQUIRE_DATABASE` con el valor `1`.
5. `infra/proxy.js` ya tiene ambos nombres en su lista permitida y `infra/worker.js` los pasa a Cloudflare Containers. `wrangler.jsonc` conserva las variables del panel mediante `keep_vars`; no es necesario modificar el código ni desplegar para editar el panel.
6. No reinicies el contenedor de producción. Para validar una nueva configuración, usa un entorno de prueba aislado o acuerda expresamente una ventana de reinicio con el operador.

Cloudflare solo se comprobó en el código del Worker/proxy. Esta sesión no consultó el panel remoto ni demostró que el secreto esté cargado, que la instancia lo haya recibido, que la red permita acceder a Supabase ni que la conexión TLS funcione desde Containers.

## Verificación de PostgreSQL con datos sintéticos

La suite unitaria local se ejecuta sin acceder a PostgreSQL ni Supabase:

```powershell
py -3 -m pytest backend\tests -q
```

El fixture de `backend/tests/conftest.py` limpia credenciales importadas desde `.env` y bloquea el adaptador PostgreSQL para todos los tests que no estén marcados como integración.

Usa una instancia PostgreSQL de desarrollo aislada, publicada solo en loopback, y una cuenta sintética activa con permiso de escritura (`admin_empresa` o `analista`) en **dos empresas sintéticas distintas**. No uses ningún DSN remoto ni IDs de usuarios/empresas reales. Inyecta estas variables desde un gestor seguro al proceso que ejecuta la prueba, no desde la línea de comandos ni un archivo versionado:

- `AREX_CONSOLIDATION_TEST_DATABASE_URL`: DSN de la instancia aislada de pruebas.
- `AREX_CONSOLIDATION_INTEGRATION_TESTS=1`.
- `AREX_CONSOLIDATION_TEST_OWNER_ID`: UUID de `auth.users` de prueba.
- `AREX_CONSOLIDATION_TEST_COMPANY_ID`: primera empresa autorizada.
- `AREX_CONSOLIDATION_TEST_OTHER_COMPANY_ID`: segunda empresa autorizada para el mismo usuario.

El fixture permite el acceso a la base solo a esta prueba marcada, configura `AREX_AGENT_REQUIRE_DATABASE=1` durante su ejecución y restaura el aislamiento al terminar. Rechaza DSN remotos antes de abrir una conexión. El test inspecciona el rol de conexión y su membresía, atributos no privilegiados de `arex_agent_runtime`, RLS/políticas, permisos, contexto por transacción, creación/guardado de proyecto, snapshots, restauración con caché vacía, perfil recalculado, relación confirmada y aislamiento entre ámbitos. Crea y borra únicamente un proyecto con identificador aleatorio. El login del DSN debe ser de runtime de la instancia de pruebas, no una conexión privilegiada:

```powershell
py -3 -m pytest backend\tests\test_consolidation_postgres_integration.py -q
```

La prueba con caché vacía verifica la ruta de recuperación PostgreSQL que usa un proceso nuevo, pero no reinicia un servicio ni una instancia Cloudflare. Después de aprobar esa prueba en el entorno de pruebas, se requiere una prueba manual adicional de ciclo completo: guardar el proyecto desde FastAPI, detener y volver a iniciar **solo el backend de pruebas**, recuperar el proyecto con el mismo usuario/empresa y verificar sus fuentes y relación. No reiniciar producción.

Sin `AREX_CONSOLIDATION_INTEGRATION_TESTS=1`, el test se omite intencionalmente. Con el opt-in activo, falta de DSN dedicado, host no local o de cualquiera de los tres UUIDs provoca un error de configuración explícito, no una conexión a los valores de `.env`.

## Limitación de perfiles

La migración no define una tabla de perfiles. AREX conserva snapshots, metadatos de fuente y relaciones; después de recuperar, el endpoint vuelve a calcular el perfil a partir del DataFrame restaurado. La prueba compara el perfil recalculado, no una copia persistida de resultados de perfilado.