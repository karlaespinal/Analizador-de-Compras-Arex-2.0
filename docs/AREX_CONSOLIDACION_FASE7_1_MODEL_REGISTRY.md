# AREX Connected Intelligence Engine — Fase 7.1

## Alcance

Se incorporó un registro de modelos publicados y el primer consumidor operativo, Datos Lineal. La publicación toma un snapshot identificable del proyecto persistente; no reemplaza los motores de relaciones, ETL, calidad, analítica ni MDM de las fases anteriores. No se inició la Fase 7.2.

## Arquitectura

- `backend/services/model_registry.py` valida el proyecto y controla ciclo de vida, snapshots, versiones, hashes, acceso al contexto y consumo de fuentes.
- `backend/api/routes/model_registry.py` expone el registro bajo `/api/v1/consolidation/models`; `backend/main.py` registra el router con el prefijo API existente.
- El catálogo de borradores/publicaciones, validaciones y versiones usa JSONB; cada fuente versionada apunta a un artefacto `Parquet` (preferido) o `XLSX`, almacenado como `BYTEA` con deduplicación por SHA-256 dentro del ámbito autorizado.
- Los datos se copian al registro al publicar para que una versión sobreviva a cambios o eliminación del proyecto. No se incluyen filas en las respuestas del catálogo o del Data Context; las filas solo se cargan bajo demanda en páginas limitadas.
- `backend/services/consolidation/storage.py` marca como `stale` las publicaciones validadas/publicadas cuando el proyecto cambia, en la misma transacción de persistencia. Las versiones anteriores permanecen inmutables.
- La migración `supabase/migrations/20261221000100_model_registry.sql` crea cuatro tablas con RLS, índices, claves foráneas y un trigger acotado que elimina artefactos sin referencias después de borrar sus relaciones.

Límites de almacenamiento actuales: 40 fuentes por modelo, 64 MiB por artefacto y 128 MiB acumulados por publicación. Son límites locales de PostgreSQL, no una recomendación de almacenamiento a escala productiva.

## Ciclo de vida y validación

Estados: `draft`, `in_validation`, `validated`, `published`, `stale` y `archived`.

La validación bloquea fuentes no persistentes/no disponibles, relaciones pendientes o `N:N`, hallazgos de error del Modelador, pipelines activos sin resultado completado, catálogo semántico inválido, reglas de calidad de severidad bloqueante incumplidas y referencias MDM no vigentes. Advertencias no bloqueantes —por ejemplo, tablas desconectadas o ausencia de medidas/dimensiones— quedan visibles y exigen aceptación explícita al publicar.

La validación y publicación usan revisiones optimistas del registro y del proyecto. Si el proyecto cambia durante la validación/publicación, la operación no confirma la versión. Una validación `in_validation` abandonada se recupera al consultar el catálogo/modelo después de dos minutos: vuelve a `draft` si nunca hubo versión, o a `stale` si ya existía una.

Al publicar nuevamente se incrementa `version`; no se actualizan snapshots anteriores. Archivar impide nuevos consumos, pero conserva versiones y sesiones derivadas ya existentes.

## API

Todas las rutas requieren autenticación Bearer y contexto empresarial autorizado mediante `X-AREX-Company` cuando aplica.

| Ruta | Uso |
| --- | --- |
| `GET /api/v1/consolidation/models` | Búsqueda, categoría, estado, intervalo de publicación y paginación (`offset`, `limit` hasta 100). |
| `POST /api/v1/consolidation/models/projects/{project_id}` | Crear borrador con revisión esperada del proyecto; no publica. |
| `GET /api/v1/consolidation/models/{model_id}` | Consultar estado/revisión del modelo. |
| `POST /api/v1/consolidation/models/{model_id}/validate` | Validar proyecto, calidad, pipelines, semántica y MDM. |
| `POST /api/v1/consolidation/models/{model_id}/publish` | Publicar una nueva versión con aceptación explícita de advertencias. |
| `POST /api/v1/consolidation/models/{model_id}/archive` | Archivar con revisión esperada. |
| `GET /api/v1/consolidation/models/{model_id}/versions` | Historial de versiones y hashes. |
| `GET /api/v1/consolidation/models/{model_id}/versions/{version}` | Recuperar snapshot y comprobar su SHA-256. |
| `GET /api/v1/consolidation/models/{model_id}/versions/{version}/context` | Data Context metadata-only para consumidores futuros. |
| `GET /api/v1/consolidation/models/{model_id}/versions/{version}/sources` | Listar fuentes y metadatos de esa versión. |
| `GET /api/v1/consolidation/models/{model_id}/versions/{version}/sources/{source_id}/preview` | Preview paginado y proyectado, máximo 100 filas por solicitud. |
| `POST /api/v1/consolidation/models/{model_id}/versions/{version}/sources/{source_id}/consume` | Crear una sesión temporal independiente en Datos Lineal, conservando procedencia. |

Las rutas quedaron registradas en OpenAPI y el router devuelve `401` sin autenticación. UUID inválidos, estados, límites y propiedades extra de los contratos se validan en backend.

## Seguridad y autorización

- RLS permanece activa en modelos, versiones, referencias a fuentes y artefactos. La capa de API comprueba la empresa activa/autorizada y PostgreSQL valida el ámbito de cada transacción.
- Miembros autorizados de la empresa pueden descubrir y leer publicaciones del ámbito compartido. Crear/validar/publicar requiere permiso de escritura; debido a la propiedad individual de proyectos, validar y publicar se limita además al propietario del proyecto. Archivar lo puede hacer el propietario o un `admin_empresa` autorizado.
- Las versiones son de solo inserción y lectura; el rol de ejecución no recibe permisos `UPDATE`/`DELETE` sobre snapshots ni permiso `DELETE` sobre modelos. El archivo cambia solo el estado del registro superior.
- Las publicaciones de otra empresa no se consultan por UUID; las comprobaciones negativas autenticadas devolvieron rechazo. El `Data Context` no contiene registros y los previews revalidan modelo, versión, fuente, empresa y autorización en cada petición.
- Al consumir una fuente se deserializa un artefacto con SHA-256 verificado y se crea un `DataSession` con copia profunda. Las transformaciones de Datos Lineal afectan esa copia temporal, no el snapshot publicado.
- No se añadió `service_role`, SQL libre ni credenciales al frontend; no se modificaron `.env` ni `frontend/native/config.js`.

## Interfaz

`Modelos Guardados` permite buscar por nombre/descripción, categoría, estado y fecha; paginar; abrir versiones; revisar fuentes, relaciones, pipelines, semántica y resultados de calidad; validar, publicar con confirmación y archivar. El borrador del proyecto actual está separado de la publicación.

Datos Lineal conserva la carga tradicional de Excel/CSV y las sesiones existentes. Añade búsqueda de modelos publicados/desactualizados, selección explícita de versión/fuente, preview y consumo como sesión independiente. La metadata de la sesión expone nombre, versión, fuente y hash de procedencia.

## Contrato de contexto para módulos futuros

El endpoint `.../versions/{version}/context` devuelve empresa/usuario autorizados, identificador y versión fijada, hash, fuentes referenciadas, relaciones, medidas, dimensiones, jerarquías y restricciones. No devuelve filas ni concede acceso directo a PostgreSQL.

Contratos preparados, no integraciones activas:

- **Dashboard:** medidas, dimensiones, jerarquías, filtros y consultas semánticas fijados a una versión.
- **Proyectado:** referencias autorizadas a ventas, inventario, compras, tránsito, demanda y datos maestros.
- **Forecasting:** series temporales validadas con grano y claves dimensionales declaradas.
- **AREX IA:** descubrimiento del catálogo y herramientas backend con filtros/operaciones tipadas; sin SQL libre ni acceso indiscriminado.

Dashboard, Proyectado, Forecasting y AREX IA no fueron modificados ni conectados en esta fase.

## Archivos

- Backend: `backend/api/routes/model_registry.py`, `backend/services/model_registry.py`, `backend/schemas/model_registry.py`, `backend/main.py`, `backend/services/consolidation/storage.py`, `backend/services/consolidation/projects.py`, `backend/services/data_sessions.py`, `backend/api/routes/data.py`, `backend/schemas/data_preview.py`.
- Frontend: `frontend/native/js/modules/consolidation-model-registry.js`, `frontend/native/js/modules/consolidation.js`, `frontend/native/js/modules/data-lineal.js`, `frontend/native/js/services/active-dataset.js`, `frontend/native/css/modules/consolidation.css`, `frontend/native/css/modules/data-lineal.css`.
- Persistencia/pruebas: `supabase/migrations/20261221000100_model_registry.sql`, `backend/tests/test_model_registry.py`, `backend/tests/model_registry_local_certification.py`, `frontend/native/tests/model-registry.test.mjs`.

## Validación local

El harness `backend/tests/model_registry_local_certification.py` verifica primero contenedor y loopback, aplica idempotentemente la migración solo en `supabase_db_agent-lab-20261217`, crea una identidad/membresía y login temporal de mínimo privilegio, y ejecuta el ciclo local. Para probarlo con autorización y recursos equivalentes:

```powershell
py -3 backend\tests\model_registry_local_certification.py
```

El harness usa Supabase Auth local (`127.0.0.1:54321`), PostgreSQL local (`127.0.0.1:54322`) y un Uvicorn propio en `127.0.0.1:18011`; no toca `8010/8011`. Intercepta `config.js` en la respuesta del navegador con URL/clave locales y aborta cualquier request a `*.supabase.co`, sin cambiar el archivo de configuración del proyecto. El archivo estático actual mantiene su configuración preexistente; no se recomienda usar un navegador local fuera del harness hasta configurar un endpoint local explícito con autorización.

El escenario sintético incluyó siete fuentes, seis relaciones `N:1`, un pipeline `trim`, una regla bloqueante de SKU obligatorio, catálogo semántico, snapshot de `Parquet`/fallback verificado, preview paginado y dos publicaciones. Proyecto de prueba `6e0fa208-fdaf-4d86-9367-3d95fcd118a8`; ejecución ETL `61d0d83a-b4a2-4737-849d-a0be01866640`; versiones `1` y `2`. Tras reiniciar el proceso dedicado, ambos hashes/versiones se recuperaron; acceso desde la segunda empresa local fue rechazado.

Limpieza verificada: cero modelos/versiones/artefactos sintéticos, proyectos/fuentes, sesiones, cuenta/perfil/membresía Auth y login PostgreSQL temporal; se conservaron las dos empresas existentes. No hubo migración remota, despliegue, commit ni cambios a `.env`.

### Resultados de regresión

- `py -3 -m pytest backend\tests -q`: **368 passed, 3 skipped, 7 warnings**.
- Pruebas JavaScript/infraestructura (`node --test frontend\native\tests\*.test.mjs infra\cloudflare.test.mjs infra\proxy.test.mjs`): **44/44 passed**.
- E2E PostgreSQL/Auth/RLS local y Chromium autenticado con reinicio real: **PASS**, separado de la suite pytest.
- `git diff --check`: sin errores de whitespace. Git mostró advertencias generales de normalización LF/CRLF.
- Siete warnings backend preexistentes/no bloqueantes: deprecación Starlette/httpx, `SettingWithCopyWarning` en edición heredada y deprecaciones NumPy de `timedelta`; no se originan en Model Registry.

## Limitaciones

- La paginación del catálogo usa `offset` limitado; no hay cursor para colecciones extremadamente cambiantes. Las fuentes por versión tienen límite de 40.
- La publicación crea una copia inmutable en BYTEA cuando el hash no existe en el registro; la deduplicación es por bytes dentro del ámbito, pero aún no hay object storage.
- La sesión de Datos Lineal es temporal y vive en memoria; al reiniciar el backend se recrea seleccionando de nuevo el modelo. El registro/versiones sí persisten.
- Las capacidades de módulos futuros son contratos, no integraciones. No se publica un catálogo dinámico de propietarios/permisos distintos al ámbito de empresa y propietario del proyecto.
- La aplicación nativa conserva su import map existente de Supabase JS desde `esm.sh`; el E2E no envía datos de negocio allí, pero una ejecución completamente air-gapped requeriría alojar ese SDK localmente.
- Una primera exploración Chromium previa a la interceptación segura usó la configuración estática existente y pudo intentar autenticar contra el dominio Supabase productivo; no se utilizó una cuenta real ni se escribió en producción, pero esa ejecución no conservó la lista de destinos, por lo que no se puede afirmar que no hubo una petición. Todas las repeticiones posteriores inyectaron la configuración local, bloquearon dominios `*.supabase.co` y reportaron cero destinos de Auth remotos. No volver a ejecutar pruebas de navegador con la configuración estática actual sin un override local aprobado.

La fase cubre publicación efectiva y el primer consumo desde Datos Lineal; las cuatro integraciones restantes permanecen preparadas/documentadas, no certificadas como consumidoras.