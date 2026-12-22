# AREX Consolidación — Fases 2A y 2B

## Funcionalidad entregada

- Proyectos temporales conservan el vencimiento en memoria existente. `POST /api/v1/consolidation/projects/{project_id}/save` crea un snapshot persistente cuando PostgreSQL está configurado.
- Los snapshots de fuentes y las relaciones se guardan en las tablas privadas `arex_agent.consolidation_*`; las fuentes de Datos Lineal se convierten en snapshots propios al guardar, por lo que su vencimiento no elimina la copia persistente.
- `GET /projects` combina borradores locales con proyectos persistentes recuperables; los proyectos persistentes mantienen una revisión optimista y sus actualizaciones atómicas se rechazan con `409` si la revisión cambió.
- Relaciones entre fuentes y hojas se sugieren mediante encabezados, vocabulario semántico, tipos, valores coincidentes, cobertura por valores y por filas, unicidad y patrones. El score es evidencia relativa, no probabilidad.
- Los pesos por defecto siguen la propuesta inicial y pueden ajustarse desde el backend con `AREX_CONSOLIDATION_RELATIONSHIP_WEIGHTS` como objeto JSON con todos los componentes; el servidor valida y normaliza los valores.
- Para conjuntos mayores a 5,000 filas se usa una muestra determinística para descubrir candidatos. La sugerencia queda marcada como muestreada y no puede confirmarse hasta ejecutar `/relationships/{relationship_id}/validate`, que recalcula métricas y confianza sobre todas las filas. La búsqueda tiene límites de 400 columnas llave y 20,000 pares compatibles por proyecto.
- Se pueden crear relaciones manuales de clave simple o compuesta, validar, confirmar, rechazar y eliminar. Los casos N:N se muestran con advertencias y no pueden confirmarse como relaciones directas.
- La interfaz de Relaciones Inteligentes muestra cardinalidad, puntuación, muestras de coincidencias/no coincidencias, nulos, duplicados, riesgos y estado de revisión. Ninguna recomendación se activa automáticamente.
- Las escrituras de empresa requieren el rol autenticado `admin_empresa` o `analista`; la lectura y las políticas RLS se limitan al propietario y al ámbito de empresa autenticado.

## Persistencia y despliegue

1. La migración `20261217000200_consolidation_storage.sql` fue reportada como aplicada en Supabase; no se debe volver a ejecutar para esta validación.
2. Consolidación reutiliza el pool PostgreSQL de `backend.services.arex_agent.storage`; no crea una conexión ni un pool separado. `SUPABASE_URL` y `SUPABASE_ANON_KEY` solo autentican al usuario y no sustituyen el DSN PostgreSQL.
3. Configura el secreto `AREX_AGENT_DATABASE_URL` en FastAPI/Cloudflare con una conexión PostgreSQL TLS y el mismo login de servicio de mínimo privilegio usado por AREX Agent. Ese login debe poder ejecutar `SET ROLE arex_agent_runtime`; el rol runtime continúa siendo `NOLOGIN`, no superusuario y sujeto a RLS.
4. Configura `AREX_AGENT_REQUIRE_DATABASE=1` en el backend. Esto hace que la ausencia del DSN falle de forma explícita, también al consultar la persistencia, en vez de presentar la ausencia de PostgreSQL como una lista vacía. Una solicitud de guardado falla con HTTP 503 si la conexión no está disponible; no cambia el proyecto a persistente ni elimina el borrador local.
5. El Worker permite reenviar ambos nombres de variable a Containers (`infra/proxy.js`), pero el repositorio no puede confirmar los valores/secreto guardados en el panel remoto ni el entorno que recibió la instancia. No reiniciar ni desplegar producción para esta revisión.
6. La prueba real, optativa y destructiva solo respecto de su propio proyecto sintético, está en `backend/tests/test_consolidation_postgres_integration.py`. Configura sus variables de prueba y ejecútala según `docs/AREX_CONSOLIDACION_POSTGRESQL.md`; no reutilices usuarios empresariales ni ejecutes contra proyectos con datos reales.

Los datos tabulares no se guardan como JSON. Cada fuente se serializa como snapshot XLSX dentro de `BYTEA`, con manifiesto de tipos en JSONB; el proceso conserva identificadores textuales y ceros iniciales. Los límites actuales son 5,000,000 celdas por fuente, 64 MiB por snapshot, 128 MiB por proyecto y 20 proyectos persistentes por usuario. El formato XLSX es una decisión provisional para reutilizar las dependencias actuales; no equivale a almacenamiento de objetos ni está optimizado como Parquet.

No se configuraron R2, servicios de pago, workers ni infraestructura nueva. Antes de manejar volúmenes o concurrencia de producción, conviene trasladar los artefactos a almacenamiento de objetos compatible y mantener PostgreSQL solo para metadatos y versionado.

## APIs añadidas

- `POST /api/v1/consolidation/projects/{project_id}/save`
- `POST /api/v1/consolidation/projects/{project_id}/relationships/detect`
- `GET /api/v1/consolidation/projects/{project_id}/relationships`
- `POST /api/v1/consolidation/projects/{project_id}/relationships`
- `POST /api/v1/consolidation/projects/{project_id}/relationships/{relationship_id}/validate`
- `POST /api/v1/consolidation/projects/{project_id}/relationships/{relationship_id}/decision` con `confirm` o `reject`
- `DELETE /api/v1/consolidation/projects/{project_id}/relationships/{relationship_id}`

Todos los endpoints conservan la autenticación existente y los modelos quedan documentados en OpenAPI.

## Pruebas y estado

Ejecutar desde `analizador_compra`:

```powershell
py -m pytest backend\tests -q
```

En la auditoría de regresión: antes del aislamiento se registraron **182 aprobados, 58 fallidos, 14 errores y 1 omitido**; después, **243 aprobados y 1 omitido** (incluye tres tests nuevos de aislamiento). Los 14 errores aparecían asociados a la ejecución/limpieza de pruebas con el almacenamiento PostgreSQL activado desde configuración local; no se repitieron en la suite aislada. La prueba Node del proxy no se ejecutó porque Node no está instalado. Persisten siete advertencias no bloqueantes de `Starlette/httpx`, `SettingWithCopyWarning` y deprecaciones NumPy.

La prueba unitaria de snapshots cubre ida y vuelta, nulos, tipos y ceros iniciales. La prueba PostgreSQL real está opt-in y exige `AREX_CONSOLIDATION_TEST_DATABASE_URL` dedicado más IDs sintéticos autorizados; no hereda `AREX_AGENT_DATABASE_URL` desde `.env`. En esta auditoría no se conectó a PostgreSQL/Supabase, por lo que conexión real, RLS remoto, recuperación tras reinicio del proceso y aislamiento entre empresas no se verificaron. Los perfiles no se guardan como una tabla independiente: se recalculan a partir del snapshot persistido.

## Aún no implementado

- El Modelador visual, joins físicos, anexado vertical, transformaciones, calidad, reconciliación, linaje, MDM, actualizaciones incrementales, consultas multidimensionales, medidas empresariales e integraciones con Dashboard/Proyectado/AREX IA siguen fuera de esta entrega.
- No se publican modelos ni se ejecutan consultas analíticas sobre relaciones; confirmar una relación solo guarda una definición lógica validada.
- No hay cola de trabajos; la detección y las validaciones completas se ejecutan en una tarea FastAPI síncrona.
- La persistencia requiere aplicar la migración en cada entorno. Hasta entonces, los proyectos siguen siendo temporales y no sobreviven a un reinicio.