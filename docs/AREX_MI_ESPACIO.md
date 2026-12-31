# Mi Espacio

## Publicación

El Worker arex-analytics-test quedó en la versión `f7ebc408-d5af-4a6a-be0f-2835f882df40`. El dominio arexanalytics.com y el subdominio workers.dev devolvieron 200 y X-AREX-Space-Startup con valor ready. Ambos publicaron siete rutas de Mi Espacio. La biblioteca, el estado de almacenamiento y el panel administrativo rechazaron solicitudes anónimas con 401. El bucket sin acceso público superó la prueba de escritura, lectura y borrado de un objeto sintético mediante Wrangler. La prueba completa de usuario se hizo en laboratorio, con identidades sintéticas y almacenamiento aislado. No se utilizaron sesiones de clientes.

La versión anterior del Worker era `82d761fb-095f-4aa7-bb8d-b9e2c1afa2f0`. Ante un incidente, revisar los enlaces y secretos antes de volver a una versión anterior. Conservar las tablas y objetos existentes. Volver al Worker anterior dejaría la biblioteca fuera de servicio.

El 30 de diciembre de 2026 se aplicaron las versiones 20261222000200, 20261223000100, 20261228000100, 20261229000100 y 20261229000400. El historial vinculado quedó al día con 22 versiones. Se comprobaron siete tablas privadas con RLS, 16 políticas y una fila de configuración. Antes y después se contaron cinco cuentas, cinco membresías activas, dos aceptaciones, un proyecto de consolidación y cero preferencias de apariencia. Estos conteos no comparan el contenido de cada fila. El respaldo local cifrado solo cubre la estructura de public, arex_admin y arex_agent.

Usar `npm run check:space` con el proyecto vinculado de Supabase y el Python del backend disponible. Se puede seleccionar el ejecutable con AREX_PYTHON. El comando compara las versiones, valida el destino de la conexión y ejecuta `infra/space-check.sql` en una transacción de solo lectura bajo arex_agent_runtime. El usuario de administración de Supabase puede carecer de permiso para asumir ese rol. Usar la conexión de aplicación.

`npm run deploy` ejecuta además las pruebas del Worker antes de publicar. Llamar directamente a Wrangler omite ese control. Revisar también `npm run validate` antes de actualizar la imagen. Las migraciones se revisan y aplican por separado.

## Fuentes activas persistentes

La migración `supabase/migrations/20261230000200_active_workspace_sources.sql` registra la referencia a la fuente y versión activa por usuario, empresa y módulo (`shared` para Datos Lineal/Dashboard y `projected` para Proyectado). No guarda copias ni URLs firmadas; al restaurar, la API vuelve a autorizar al usuario y verifica/reconstruye el snapshot privado. Aplicar esta migración antes de publicar la versión del backend que usa `/api/v1/space/active`; el chequeo de arranque marca Mi Espacio como no disponible si falta la tabla.

Las sesiones de archivos cargados directamente siguen siendo temporales. Para una fuente persistente activa, Datos Lineal registra las operaciones de transformación (no los datos duplicados) y las vuelve a aplicar al snapshot verificado tras perder la sesión; `undo` y `reset` actualizan esa configuración. Si una actualización del archivo vuelve incompatible alguna operación, la recuperación informa el conflicto y conserva la configuración. Guardar el resultado como nueva versión materializa los cambios en el snapshot y limpia la lista de operaciones.

## Archivos

En Cloudflare, SPACE_BUCKET enlaza el bucket privado arex-data-storage. El contenedor usa el host virtual space.internal y una credencial efímera por arranque. El servicio admite únicamente objetos con UUID en workspace/v1 y extensiones table u original. El cliente del navegador nunca recibe rutas privadas ni claves. Las operaciones de negocio siguen pasando por la autenticación, la verificación de empresa y PostgreSQL. Mantener AREX_AGENT_DATABASE_URL y AREX_AGENT_REQUIRE_DATABASE como secretos del Worker.

El encabezado X-AREX-Space-Startup en /api/v1/health informa del último arranque. Comprueba HEAD para una clave aleatoria y lectura del esquema con el rol de ejecución. No comprueba una sesión ni la escritura de un usuario. Si falla, verificar la conexión privada, los permisos, el bucket y el enlace antes de habilitar transferencias. Sin proveedor configurado, la biblioteca permite consultar los metadatos.

La conciliación y el vaciado de papelera requieren un proceso separado, con AREX_SPACE_MAINTENANCE_DSN y un proveedor con inventario. El contenedor web no puede enumerar el bucket. No ejecutar la conciliación contra datos reales a modo de prueba. La cuota inicial es de 1 GB por empresa y el límite lógico global es de 100 GB.

## Pruebas

Usar exclusivamente un PostgreSQL descartable en 127.0.0.1 con una base vacía llamada space_test y definir AREX_SPACE_TEST_DSN para esa sesión. Ejecutar `python -m backend.tests.space_lab` y `python -m pytest backend/tests/test_space.py`. El laboratorio trunca sus tablas sintéticas después de cada prueba. No usar una copia con información real.

Ejecutar `python -m backend.tests.privacy_local_lab` para validar la instalación completa y añadir `--partial` para ensayar la actualización incompleta. Estas pruebas levantan contenedores locales de Auth, PostgREST y PostgreSQL.
