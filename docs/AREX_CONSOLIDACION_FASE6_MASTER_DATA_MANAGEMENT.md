# AREX Analytics — Fase 6: Master Data Management

## Estado y alcance

La implementación inicial integra **Datos Maestros** en Consolidación nativa: dominios por proyecto, mapeos a fuentes existentes, normalización revisable, candidatos explicables, decisiones humanas, Golden Records con procedencia, diccionarios, relaciones y publicación derivada. La base, la autenticación y RLS usan los mecanismos existentes; las fuentes de entrada no se modifican.

Fase 6.1 añade ejecución asíncrona controlada, progreso persistido, cancelación cooperativa, detección de runs interrumpidos, blocking configurable, paginación visible, fingerprints por registro, reconciliación de fuentes y publicación con compensación. Fase 6.2 agrega una política conservadora de reuso incremental de candidatos, comparación específica de referencias, filtros de revisión y evaluación etiquetada ampliada. La certificación es **local y de una sola instancia**; no acredita coordinación distribuida ni escalamiento productivo.

## Auditoría y arquitectura

- FastAPI reutiliza el router y autorización de `backend/api/routes/consolidation.py`, la lectura autorizada `project_service.access_source`, la validación del propietario/empresa del proyecto y la persistencia PostgreSQL de Consolidación.
- El motor determinista vive en `backend/services/consolidation/mdm.py`; la persistencia relacional RLS vive en `mdm_storage.py`. No ejecuta Python/SQL arbitrario, no consulta servicios externos y no usa claves `service_role`.
- La interfaz HTML/CSS/JavaScript nativa se incorpora como pestaña interna **Datos Maestros** en `frontend/native/js/modules/consolidation-mdm.js`; no crea un módulo principal nuevo ni dependencias JavaScript.
- Las ejecuciones referencian `source_id`, `source_revision` y SHA-256 semántico de cada fuente. Los candidatos y miembros retienen únicamente los atributos mapeados, clave estable y procedencia necesaria para revisión/auditoría; no copian DataFrames completos a metadata del proyecto.
- El Golden Record es derivado. Una decisión explícita `duplicate` crea/actualiza el grupo; alias, equivalencia, OEM, sustitución y compatibilidad se guardan como relaciones distintas y no fusionan registros.

## Modelo y persistencia

La migración `20261220000100_master_data_management.sql` crea las tablas base. La migración aditiva `20261220000200_mdm_execution_lifecycle.sql` amplía el ciclo de ejecución y la integridad RLS; nunca se modifica retroactivamente la migración base.

La migración base crea en `arex_agent`:

- `mdm_domains`: definición, mapeos, reglas y revisión optimista.
- `mdm_runs` y `mdm_candidates`: huellas de fuentes, versión del algoritmo, métricas, payload limitado y estado/decisión.
- `mdm_golden_records` y `mdm_golden_members`: atributos sobrevivientes, excepciones, conflictos, fuentes originales y huellas.
- `mdm_relations`: alias, equivalencias, referencias OEM, sustituciones dirigidas y compatibilidad.
- `mdm_dictionary_entries`: valores por atributo, tipo, evidencia, responsable y revisión.
- `mdm_audit`: historial append-only.
- `mdm_publications`: fuente derivada vigente, revisión/hash semánticos y estado de actualidad.

La migración 002 agrega etapas, progreso, contadores, error/cancelación, timestamps y `worker_instance` a `mdm_runs`, índice único para impedir dos ejecuciones activas del mismo dominio y `mdm_record_fingerprints` (último fingerprint por fuente/clave estable). Refuerza además los `WITH CHECK` de escritura para asegurar que referencias de fuentes pertenezcan al mismo proyecto; las referencias históricas no usan FK con cascada, para poder auditar fuentes eliminadas.

Las tablas tienen claves foráneas, índices y RLS habilitado. Las políticas comprueban `scope`, propietario/actor, empresa activa, proyecto y, al insertar referencias nuevas, que los `source_id` sean del proyecto; runs y diccionarios validan también el actor que los crea/modifica. Las mutaciones permiten `personal`, `admin_empresa` y `analista`. `mdm_audit` es append-only para el runtime. El E2E usa un login `NOSUPERUSER`, `NOBYPASSRLS` de mínimo privilegio y prueba lecturas y escrituras desde una segunda empresa.

**No se ha aplicado ninguna migración remota.** El harness de certificación aplica de forma idempotente ambas migraciones solo al contenedor local verificado. Aplicación manual, únicamente en el PostgreSQL aislado autorizado:

```powershell
docker cp 'supabase\migrations\20261220000100_master_data_management.sql' 'supabase_db_agent-lab-20261217:/tmp/20261220000100_master_data_management.sql'
docker exec 'supabase_db_agent-lab-20261217' 'psql' '-X' '-v' 'ON_ERROR_STOP=1' '-U' 'postgres' '-d' 'postgres' '-f' '/tmp/20261220000100_master_data_management.sql'
docker cp 'supabase\migrations\20261220000200_mdm_execution_lifecycle.sql' 'supabase_db_agent-lab-20261217:/tmp/20261220000200_mdm_execution_lifecycle.sql'
docker exec 'supabase_db_agent-lab-20261217' 'psql' '-X' '-v' 'ON_ERROR_STOP=1' '-U' 'postgres' '-d' 'postgres' '-f' '/tmp/20261220000200_mdm_execution_lifecycle.sql'
```

Verificar RLS/tablas antes de probar:

```powershell
docker exec 'supabase_db_agent-lab-20261217' 'psql' '-X' '-U' 'postgres' '-d' 'postgres' '-c' "SELECT tablename, rowsecurity FROM pg_tables WHERE schemaname='arex_agent' AND tablename LIKE 'mdm_%' ORDER BY tablename;"
```

La reversión elimina los datos MDM. Tras respaldo y autorización **solo en una instancia desechable local**, se puede ejecutar:

```sql
BEGIN;
DROP TABLE IF EXISTS arex_agent.mdm_record_fingerprints;
DROP TABLE IF EXISTS arex_agent.mdm_publications;
DROP TABLE IF EXISTS arex_agent.mdm_audit;
DROP TABLE IF EXISTS arex_agent.mdm_dictionary_entries;
DROP TABLE IF EXISTS arex_agent.mdm_relations;
DROP TABLE IF EXISTS arex_agent.mdm_golden_members;
DROP TABLE IF EXISTS arex_agent.mdm_golden_records;
DROP TABLE IF EXISTS arex_agent.mdm_candidates;
DROP TABLE IF EXISTS arex_agent.mdm_runs;
DROP TABLE IF EXISTS arex_agent.mdm_domains;
COMMIT;
```

No ejecutar este rollback en producción.

La reversión de la migración 002 es separada y **destructiva para el historial de fingerprints y estados**. Solo después de detener el código Fase 6.1, respaldar y confirmar que no haya runs activos, el rollback local conceptual es:

```sql
BEGIN;
UPDATE arex_agent.mdm_runs SET status='failed'
WHERE status IN ('pending','running','cancellation_requested','cancelled');
DROP INDEX IF EXISTS arex_agent.mdm_runs_one_active_per_domain_idx;
DROP INDEX IF EXISTS arex_agent.mdm_runs_recovery_idx;
DROP INDEX IF EXISTS arex_agent.mdm_record_fingerprints_run_idx;
DROP TABLE IF EXISTS arex_agent.mdm_record_fingerprints;
ALTER TABLE arex_agent.mdm_runs DROP CONSTRAINT IF EXISTS mdm_runs_status_check;
ALTER TABLE arex_agent.mdm_runs ADD CONSTRAINT mdm_runs_status_check
  CHECK (status IN ('completed','stale','failed'));
ALTER TABLE arex_agent.mdm_runs
  DROP COLUMN IF EXISTS stage, DROP COLUMN IF EXISTS progress,
  DROP COLUMN IF EXISTS processed_count, DROP COLUMN IF EXISTS total_count,
  DROP COLUMN IF EXISTS execution_state, DROP COLUMN IF EXISTS error,
  DROP COLUMN IF EXISTS cancel_reason, DROP COLUMN IF EXISTS started_at,
  DROP COLUMN IF EXISTS finished_at, DROP COLUMN IF EXISTS heartbeat_at,
  DROP COLUMN IF EXISTS worker_instance;
GRANT DELETE ON arex_agent.mdm_domains TO arex_agent_runtime;
COMMIT;
```

Después se debe restaurar la definición original de políticas RLS ejecutando, en un paso separado, la migración 001 idempotente y volver a desplegar/reiniciar únicamente código compatible con ese esquema. No se ejecutó esta reversión.

## Normalización y resolución

- Cada dominio configura atributos, tipos, obligatoriedad, claves empresariales, pesos, comparador, umbral, blocking, contradicción crítica y supervivencia. Se exige al menos una clave empresarial y una clave estable de fila por fuente.
- Reglas disponibles: `unicode_nfkc`, `strip`, `collapse_whitespace`, `casefold`, `accent_fold`, `remove_spaces`, `remove_hyphens`, `remove_punctuation`. Se conserva siempre el original. Guiones, signos y ceros iniciales no se alteran salvo regla explícita.
- La vista previa muestra original/normalizado sin modificar ni publicar fuentes. El diccionario es por proyecto/dominio, se aplica a la siguiente ejecución y una edición incrementa la revisión, invalida runs y marca la publicación como desactualizada.
- Blocking une estrategias configurables `exact`, `prefix`, `tokens` y `ngrams`; las claves empresariales compuestas generan una clave canónica conjunta. Pares repetidos se deduplican y cada candidato conserva evidencia de atributos y estrategias. Fabricante+referencia, identificadores fiscales y atributos técnicos se expresan como atributos/claves compuestas del dominio, no como reglas sectoriales fijas.
- Los bloques mayores al límite configurable se subdividen por otros atributos. Si aún hay combinaciones que no se pueden evaluar dentro del tope, el resultado incluye `candidate_search_complete=false`, detalle/advertencia y no afirma cobertura total. Si se alcanza el máximo de comparaciones/candidatos por ejecución o por registro, el run falla explícitamente y no publica candidatos parciales.
- El comparador `text_similarity` combina `difflib.SequenceMatcher` y Jaccard de tokens. El nuevo comparador opcional `reference_similarity` preserva ceros y sufijos, requiere códigos de más de cinco caracteres y solo tolera confusiones terminales configuradas (O/0, I/L/1, S/5, Z/2, B/8); para referencias cortas o sufijos no equivalentes devuelve diferencia total. La puntuación es suma ponderada con umbral por atributo; atributos ausentes no puntúan y campos obligatorios ausentes se señalan como `insufficient_required_data`. La ausencia de clave empresarial produce `insufficient_key_data`.
- `block_if_different` produce contradicción crítica y bloquea la confirmación como identidad sin importar la puntuación. La puntuación es heurística **no probabilística**; no se reporta precisión/recall salvo en el benchmark sintético etiquetado.
- No se fusiona automáticamente. Al confirmar identidad, el backend revisa contradicciones críticas de todos los miembros, combina grupos bajo transacción y calcula cada atributo por `source_priority`, `most_complete`, `most_frequent`, `latest` o `manual`; guarda procedencia por atributo. `latest` significa fecha de carga de fuente, no fecha de actualización por registro. Las políticas `manual` sin excepción generan conflicto y bloquean publicación.
- Alias, equivalencia, referencia OEM, sustitución (dirigida) y compatibilidad tienen tipos distintos. Se pueden revertir; las entradas del diccionario se desactivan en vez de borrarse y conservan auditoría. Revertir una identidad se realiza separando un miembro con revisión optimista, y los candidatos previos relacionados vuelven a revisión.

## Cambios de fuente y Golden Records

Cada clave estable de fuente obtiene un SHA-256 reproducible de atributos originales/canónicos/normalizados; no se usa el número de fila como clave. La reconciliación clasifica nuevos, modificados, eliminados e intactos. Cambios/eliminaciones afectan solo Golden Records que referencian esas claves y ponen relaciones afectadas en `review`; miembros no afectados permanecen intactos. La primera ejecución que incorpora este historial utiliza un fallback conservador por hash global para grupos heredados. Decisiones de candidatos sin cambios se conservan; las que tocan registros modificados se marcan `review_required` con historial. Si una fuente fue eliminada, la fila de candidato histórica no se altera (RLS ya no autoriza la referencia): se conserva y el run registra en auditoría `candidate_decisions_review_source_removed`.

La actualización de candidatos ahora reutiliza un snapshot solo si el último run completo tiene la misma revisión de dominio/algoritmo, búsqueda completa y fingerprints de registro del mismo run. Para cambios de hasta 50% puntúa pares de bloques relacionados con registros nuevos/modificados y elimina pares obsoletos de eliminados/modificados; candidatos intactos conservan evidencia, estado y decisión. El resto usa `full_domain_rebuild`, incluido primer baseline, revisión/reglas/diccionarios/algoritmo incompatibles, cobertura previa incompleta, fingerprints desalineados o más de 50% de cambios. El porcentaje es política operativa conservadora, no un umbral de rendimiento aprendido. Ambos caminos verifican equivalencia en pruebas contra rebuild completo.

Un Golden Record conserva identificador maestro, dominio, atributos, conflictos, revisión, miembros, valores originales/normalizados, versión y hash de fuente. Las correcciones manuales exigen motivo y usuario; quedan en auditoría. Los grupos rechazan contradicciones configuradas como críticas. La consistencia de similitud no se interpreta transitivamente como probabilidad; se documenta como una regla determinista por dominio.

## Publicación

La publicación requiere un run completo para la revisión actual y verifica que las huellas de fuente no hayan cambiado después de ese run. El backend captura revisiones/estado de Golden Records y las vuelve a comprobar con bloqueo `FOR UPDATE` al confirmar `mdm_publications`. Cada publicación recibe un `source_id` nuevo y conserva la fuente publicada anterior. Si falla la transacción de metadata o el Golden Record cambió, se intenta compensar eliminando únicamente la fuente derivada recién creada y versionada; si la compensación no se confirma, la API devuelve `503` con el ID de la fuente para revisión operativa. `is_current` se invalida al cambiar registros o fuentes. No se alteran modelos analíticos, fuentes originales ni la última publicación válida.

## API

Todos los endpoints heredan autenticación, `X-AREX-Company`, autorización por proyecto y permisos de escritura/lectura del router existente. Las definiciones, decisiones y overrides usan revisiones; las consultas paginan y limitan resultados. La bandeja de candidatos admite estado, texto sobre el payload, estrategia, fuente, contradicción y rango de puntuación; los límites/valores se validan y la consulta usa parámetros SQL.

| Operación | Endpoint |
|---|---|
| Listar/crear dominios | `GET/POST /api/v1/consolidation/projects/{project_id}/mdm/domains` |
| Editar dominio | `PUT .../mdm/domains/{domain_id}` |
| Preview de normalización | `POST .../mdm/domains/{domain_id}/preview` |
| Encolar/listar runs | `POST .../runs` (`202`), `GET .../runs?offset=&limit=` |
| Consultar/cancelar run | `GET .../runs/{run_id}`, `POST .../runs/{run_id}/cancel` |
| Listar candidatos | `GET .../runs/{run_id}/candidates` |
| Registrar decisión humana | `POST .../candidates/{candidate_id}/decision` |
| Consultar Golden Records y miembros | `GET .../golden-records`, `GET .../golden-records/{master_id}/members` |
| Corregir/separar miembros | `PATCH .../golden-records/{master_id}/attributes`, `DELETE .../golden-records/{master_id}/members/{source_id}/{record_key}` |
| Diccionario | `GET/POST .../dictionary`, `PUT .../dictionary/{entry_id}` |
| Relaciones y reversión | `GET/DELETE .../relations`, `DELETE .../relations/{relation_id}` |
| Auditoría y publicación | `GET .../audit`, `POST .../publish`, `GET .../publication` |

Los contratos se publican en FastAPI OpenAPI. No hay endpoint genérico de descarga de snapshots ni se exponen rutas del almacenamiento.

## Interfaz

La pestaña Datos Maestros contiene Resumen, Entidades, Normalización, Coincidencias, Registros maestros, Alias y equivalencias, Reglas y Auditoría. El editor permite configurar claves compuestas (hasta cinco), estrategias de blocking y límites de memoria estimada, tiempo, bloques, comparaciones y candidatos. La pantalla muestra estado/etapa real, contadores, tiempo, advertencias, cancelación, modo/reason de matching, candidatos reutilizados y paginadores. La bandeja de candidatos filtra por estado, texto, estrategia, fuente, contradicción y rango de puntuación. El sondeo se detiene al cambiar contexto/proyecto y usa componentes/temas AREX existentes.

## Límites operativos actuales

- Las ejecuciones usan un `ThreadPoolExecutor` local acotado a un run simultáneo por proceso y no bloquean la respuesta API; un índice PostgreSQL impide más de un estado activo por dominio. Estados persistidos: `pending`, `running`, `cancellation_requested`, `cancelled`, `completed`, `stale`, `failed`. La cancelación es cooperativa entre filas, bloques y pares; no puede interrumpir una operación indivisible de Pandas inmediatamente. No se reanudan runs tras reinicio: la primera consulta los marca `failed/server_restart` y conserva los resultados anteriores.
- Límites de dominio: 50.000 registros, 500.000 celdas mapeadas, memoria estimada de entrada por defecto 512 MiB (no es RSS ni pico de proceso), duración por defecto 300 s, 2.000 filas por bloque como máximo, 200.000 comparaciones, 10.000 candidatos y 10.000 por registro. Los límites de concurrencia/recursos siguen siendo por proceso, no coordinan ETL/Análisis ni varias instancias.
- El selector visual de columnas muestra como máximo 250 columnas por fuente; las fuentes muy anchas necesitan mapeo por otro mecanismo o una mejora de UI.
- Las listas MDM usan offset con orden determinista y límites máximos; aún no hay cursor, por lo que las páginas pueden moverse si hay escrituras concurrentes. La búsqueda tipada está implementada en la bandeja de candidatos, no de forma uniforme en todas las colecciones.
- No existe una bandeja de conflictos independiente; `conflict` se muestra en Golden Records y su historial en Auditoría. Las otras listas conservan paginación, pero aún no comparten todos los filtros tipados de candidatos.
- Los 231 pares históricos contienen 5 positivos/226 negativos y no alcanzan para calibrar umbrales empresariales. La evaluación manual ampliada ahora cubre productos, proveedores, clientes y marcas/fabricantes con particiones fijas de desarrollo/holdout y dos pares etiquetados como ambiguos, que se excluyen de la clasificación binaria. Aunque los casos etiquetados del holdout no tuvieron falsos positivos a `0,75`, sus denominadores siguen siendo diminutos; no se certifica precisión poblacional ni se afirman las metas 90%/98%. No se usaron datos empresariales reales ni etiquetas generadas por el matcher.
- Blocking con bloques subdivididos que aún exceden límites marca cobertura incompleta; revisar advertencias, en especial referencias cortas/atributos de baja cardinalidad. Una búsqueda completa sintética no garantiza recall en datos reales.
- El refresh incremental sí reusa candidatos intactos para cambios pequeños cuando el baseline, configuración y fingerprints son compatibles. Aun así reconstruye índices y fingerprints del dominio; no hay garantía de menor tiempo, como muestra el benchmark de 50k. Cambios globales, más del 50%, búsquedas previas incompletas o baselines desalineados hacen fallback explícito a `full_domain_rebuild`.
- `most_frequent` y `latest` son reglas deterministas simples; las políticas por registro/campo y excepciones complejas requieren configuración/validación adicional. No se implementa similitud global de componentes fuera de contradicciones críticas.
- La publicación crea versiones fuente históricas; no existe un garbage collector de publicaciones antiguas ni export dedicado de alias/equivalencias como varios datasets independientes. El rollback compensatorio intenta borrar la fuente nueva; si falla, la respuesta `503` incluye el ID que requiere inspección manual.
- No integra Dashboard, Proyectado, AREX IA ni modificación automática. RapidFuzz se evaluó solo como alternativa de comparación en entorno temporal y no se añadió como dependencia de producción.

## Pruebas y benchmark

Se añadieron `backend/services/consolidation/mdm_jobs.py`, `backend/tests/test_consolidation_mdm_execution.py`, `backend/tests/mdm_accuracy_evaluation.py`, pruebas de rutas/cancelación/compensación y la cobertura de recuperación incremental en `backend/tests/phase41_local_certification.py`.

La certificación local E2E completó Auth sin superadmin, diccionario, candidatos y decisión humana, publicación, reuso de un run compatible (incluida la decisión humana), baja de fuente con dos filas eliminadas y dos intactas, Golden Record marcado `conflict`, nueva fuente añadida sin fusión automática, publicación anterior `is_current=false`, cancelación sin candidatos parciales y recuperación de run interrumpido como `failed/server_restart`. Las decisiones de la fuente eliminada quedaron auditadas; se evita actualizar su fila histórica cuando RLS ya no autoriza la referencia. Antes y después del reinicio se rechazaron lecturas/escrituras desde la segunda empresa; se verificaron snapshots/fingerprints y hashes. Chromium tuvo 0 errores y 0 hosts remotos Supabase. Limpieza comprobada: cero proyectos/fuentes/fingerprints/publicaciones/identidades/logins sintéticos; dos empresas preservadas. `18011` quedó cerrado; `8010/8011` permanecieron intactos.

Benchmark histórico de Fase 6.2: 3 repeticiones; medianas; 2 fuentes balanceadas, 5% de pares exactos conocidos, atributos de referencia/descripción. P/R/F1 de 1.0 mide exclusivamente esos matches exactos sembrados, **no exactitud empresarial ni recall difuso**. RSS es el delta observado al final del pipeline, **no pico máximo**. Entorno: Windows 11, Python 3.14.10, Pandas y `psutil`; la nueva medición Fase 6.3 aparece abajo:

| Registros totales | Preparación/normalización | Blocking/puntuación | Delta RSS | Pares verdaderos | Puntuados | Comparaciones evitadas | P/R/F1 sintético |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1.000 | 50,651 ms | 10,612 ms | 917.504 bytes | 25 | 25 | 499.475 | 1,0 / 1,0 / 1,0 |
| 10.000 | 444,567 ms | 117,838 ms | 15.769.600 bytes | 250 | 250 | 49.994.750 | 1,0 / 1,0 / 1,0 |
| 50.000 | 2.677,655 ms | 833,804 ms | 78.671.872 bytes | 1.250 | 1.250 | 1.249.973.750 | 1,0 / 1,0 / 1,0 |

Referencia histórica exacta: 22 registros y 231 pares (5 positivos/226 negativos), tres repeticiones por estrategia. En `text_similarity`, los dos falsos positivos a `0,75` son `FILTER-20/FILTER-200` (score 0,980263) y una equivalencia comercial `ALT-1/ALT-2` (0,925); ambos se generaron por descripción, diámetro y fabricante, sin contradicción de referencia. En la repetición Fase 6.3, medianas por estrategia en `text_similarity`: exact 10,608 ms/131 pares; prefix 14,548 ms/143; tokens 10,153 ms/139; n-grams 16,363 ms/231; unión 15,704 ms/231. Tabla agregada de estrategias (pares/exhaustividad iguales dentro de cada comparador):

| Comparador de referencia | Umbral | Precisión | Recall clasificación | F1 | FP | FN | Recall de candidatos |
|---|---:|---:|---:|---:|---:|---:|---:|
| `text_similarity` | 0,55 | 0,625 | 1,0 | 0,769 | 3 | 0 | 1,0 |
| `text_similarity` | 0,75 | 0,714 | 1,0 | 0,833 | 2 | 0 | 1,0 |
| `text_similarity` | 0,90 | 0,714 | 1,0 | 0,833 | 2 | 0 | 1,0 |
| `reference_similarity` | 0,55 | 0,625 | 1,0 | 0,769 | 3 | 0 | 1,0 |
| `reference_similarity` | 0,75 | 1,0 | 1,0 | 1,0 | 0 | 0 | 1,0 |
| `reference_similarity` | 0,90 | 1,0 | 1,0 | 1,0 | 0 | 0 | 1,0 |

En la misma repetición Fase 6.3, las medianas de `reference_similarity` fueron exact 6,666 ms/131 pares; prefix 7,631 ms/143; tokens 8,333 ms/139; n-grams 12,778 ms/231; unión 13,868 ms/231. La comparación de tiempo no es el criterio de exactitud y estos pares no representan distribución empresarial.

En la evaluación extendida, con parámetros fijados antes de informar resultados y sin ajuste con holdout, las particiones de desarrollo/holdout a `0,75` obtuvieron P/R/F1 `1,0/1,0/1,0` y recall de candidatos `1,0` en los pares etiquetados. Denominadores positivos: producto `1/2`, proveedor `4/1`, cliente `3/1`, marca/fabricante `3/1` (desarrollo/holdout, respectivamente). Hubo dos pares ambiguos —cliente y marca/fabricante—; ambos fueron generados como pendientes de revisión humana y se excluyeron de P/R/F1. En todos los escenarios la búsqueda terminó completa y no se encontró contradicción crítica sin bloquear. Estos resultados sintéticos son demasiado pequeños y construidos para afirmar precisión poblacional o cumplir las metas de precisión ≥90%, alta confianza ≥98% y recall ≥95% en empresas reales.

RapidFuzz se había evaluado aisladamente en la certificación anterior con Python 3.14.10/Windows 11 y RapidFuzz 4.0.1, sustituyendo el comparador de cadenas bajo los mismos datos, blocking y umbrales: el resumen de métricas de los 10 escenarios fue idéntico. Mediana de matching por escenarios: `SequenceMatcher` 9,115 ms frente a RapidFuzz 2,741 ms (microbenchmark, aproximadamente 3,33×); distribución instalada 8.187.429 bytes, sin dependencias propias. No se midieron RSS ni tamaño real del contenedor. En la repetición 6.3 RapidFuzz no estaba instalado en el intérprete activo, por lo que la comparación no se repitió. No se añadió dependencia ni adaptador a producción; la alternativa funcional predeterminada sigue siendo Python estándar.

Benchmark histórico de delta de fuente de Fase 6.2, 3 repeticiones: solo modifica aleatoriamente 1%, 5% o 10% de registros (no incluye las altas y bajas del escenario Fase 6.3). Mide comparación de fingerprints y refresco de candidatos, y compara pares/puntuaciones/evidencias/contradicciones/recomendaciones con un rebuild completo independiente. Resultados exactos en las nueve combinaciones:

| N | Cambio | Diff fingerprints | Refresco incremental | Refresh completo | Reusados | Pares recalculados | Total diff+incremental |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1.000 | 1% / 5% / 10% | 6,578 / 8,966 / 7,820 ms | 11,336 / 12,599 / 11,854 ms | 12,234 / 11,982 / 11,229 ms | 25 / 19 / 21 | 0 / 6 / 4 | 17,914 / 21,566 / 19,674 ms |
| 10.000 | 1% / 5% / 10% | 68,940 / 65,704 / 69,906 ms | 135,226 / 132,265 / 135,302 ms | 166,792 / 150,641 / 164,834 ms | 242 / 221 / 194 | 8 / 29 / 56 | 204,166 / 197,970 / 205,208 ms |
| 50.000 | 1% / 5% / 10% | 447,495 / 586,375 / 506,606 ms | 968,099 / 1.323,625 / 977,446 ms | 858,323 / 1.269,229 / 903,079 ms | 1.222 / 1.129 / 1.009 | 28 / 121 / 241 | 1.415,594 / 1.910,001 / 1.484,052 ms |

En ese benchmark histórico, el tiempo de preparación es común y no está incluido en las columnas de matching. Reusar reduce pares puntuados y fue semánticamente equivalente, pero no garantiza menor tiempo: el balance por volumen fue mixto. La lectura de snapshots PostgreSQL no forma parte del microbenchmark. No se midió RSS de esos casos; el delta RSS del benchmark principal es al final del pipeline, no pico. El benchmark de 100.000 no se ejecuta porque el motor limita una ejecución a 50.000 registros. Para la medición mixta actual de Fase 6.3, ver la sección siguiente.

Regresión de la certificación local anterior: `py -3 -m pytest backend\tests -q` — **356 passed, 3 skipped, 7 warnings**; Node — **42/42 passed**. Integración PostgreSQL aislada/E2E Chromium — **3/3 passed**, con reinicio real, RLS multiempresa y limpieza. En Fase 6.3 se añadieron tres pruebas dirigidas para las etiquetas multi-dominio, casos ambiguos y deltas mixtos; su resultado y una nueva corrida completa de regresión se registran en la sección siguiente. Las advertencias previas son Starlette/httpx, pandas y NumPy ajenas al MDM.

**Estado de cierre:** los requisitos locales de Fase 6.2 para scoring conservador, reuso incremental equivalente, filtros de candidatos, persistencia/RLS, recuperación y publicación están implementados y certificados localmente. La Fase 6 no se declara certificada en su conjunto a escala empresarial: faltan cursores/filtros uniformes en todas las colecciones y un conjunto de referencia real/representativo que demuestre las metas de exactitud; la optimización incremental no fue más rápida en todos los volúmenes. RapidFuzz permanece opcional/no productivo y la coordinación sigue siendo por proceso.

## Fase 6.3 — Validación final técnica y preparación de Fase 7

### Alcance y metodología de exactitud

`backend/tests/mdm_accuracy_evaluation.py` conserva el benchmark histórico exhaustivo de 231 pares (22 registros, 5 positivos y 226 negativos) y agrega 42 casos de pares etiquetados manualmente: 15 de artículos/repuestos, 10 de proveedores, 8 de clientes y 9 de marcas/fabricantes (84 registros de origen). Las particiones fijas de desarrollo/holdout generan 428 pares binarios etiquetados (16 positivos, 410 negativos) y 2 pares ambiguos aparte. Se particiona por caso de entidad, no dividiendo pares de la misma entidad entre desarrollo y holdout. Los parámetros no se ajustan con ninguna partición en esta corrida; el holdout se informa por separado. Los pares ambiguos no se convierten artificialmente en negativos: se excluyen de las métricas binarias y se cuentan aparte como trabajo pendiente de decisión humana. La evaluación no utiliza datos reales.

Resultados del holdout a `0,75` (métricas observadas, no estimaciones poblacionales):

| Dominio | Pares etiquetados | Positivos | Ambiguos | Precisión | Recall clasificación | F1 | Recall blocking | FP / FN | Contradicciones detectadas/bloqueadas | Ambiguos en revisión |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Artículos/repuestos | 120 | 2 | 0 | 1,0 | 1,0 | 1,0 | 1,0 | 0 / 0 | 2 / 2 | 0 |
| Proveedores | 45 | 1 | 0 | 1,0 | 1,0 | 1,0 | 1,0 | 0 / 0 | 3 / 3 | 0 |
| Clientes | 27 | 1 | 1 | 1,0 | 1,0 | 1,0 | 1,0 | 0 / 0 | 2 / 2 | 1 |
| Marcas/fabricantes | 44 | 1 | 1 | 1,0 | 1,0 | 1,0 | 1,0 | 0 / 0 | 3 / 3 | 1 |

Hay solo uno o dos matches positivos por partición de holdout. Por tanto, el `1,0` observado es un conteo de aciertos en esos pocos ejemplos, no una precisión empresarial certificada; los intervalos de incertidumbre serían demasiado amplios para sostener metas poblacionales. La referencia de 231 pares históricos sigue mostrando 2 FP a `0,75` con `text_similarity` (referencia `FILTER-20/FILTER-200` y equivalencia comercial `ALT-1/ALT-2`, ambos score altos por atributos descriptivos); `reference_similarity` evita esos FP en este conjunto, pero solo con cinco positivos. En holdout, todos los casos contradictorios predefinidos fueron generados como bloqueados (2/2 producto, 3/3 proveedores, 2/2 clientes, 3/3 marcas/fabricantes); esto valida esos ejemplos concretos, no contradicciones desconocidas. El umbral debe seguir siendo configuración específica por dominio y toda decisión de identidad requiere confirmación humana.

El corpus incluye ceros iniciales, prefijos/sufijos, códigos cortos y largos, guiones/espacios, confusiones OCR terminales, referencias similares de fabricantes diferentes, dimensiones y voltajes contradictorios, posición izquierda/derecha, nombres bilingües, identificadores fiscales, nombres compartidos y equivalencia/sustitución que no equivalen a identidad. En los casos etiquetados no hubo contradicciones críticas sin bloquear; los casos ambiguos por clave ausente aparecieron como candidatos pendientes y no se puntuaron como coincidencias positivas. Esto valida comportamiento funcional en ejemplos, no cobertura de los atributos ni diversidad del mercado.

### Matching incremental frente a reconstrucción

`backend/tests/mdm_benchmark.py` se ejecutó en Windows 11, Python 3.14.10, tres repeticiones, dos fuentes balanceadas y volúmenes de 1.000, 10.000 y 50.000 registros. En cada escenario deltas deterministas del 1%, 5% y 10% contienen altas, modificaciones y bajas. Se comparan fingerprints, candidatos/puntuaciones/evidencias/contradicciones/recomendaciones y el número de resultados; las nueve combinaciones dieron delta exacto y equivalencia semántica con rebuild completo.

| N | Cambio | Altas/modificadas/bajas | Fingerprint diff | Refresh incremental | Rebuild candidatos | Reusados / recalculados | Total diff + incremental |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1.000 | 1% | 3 / 4 / 3 | 6,945 ms | 11,282 ms | 11,480 ms | 25 / 6 | 18,227 ms |
| 1.000 | 5% | 16 / 18 / 16 | 6,761 ms | 12,213 ms | 12,597 ms | 24 / 32 | 18,975 ms |
| 1.000 | 10% | 33 / 34 / 33 | 6,478 ms | 13,637 ms | 12,843 ms | 22 / 59 | 20,115 ms |
| 10.000 | 1% | 33 / 34 / 33 | 65,225 ms | 125,429 ms | 131,738 ms | 245 / 69 | 190,654 ms |
| 10.000 | 5% | 166 / 168 / 166 | 66,274 ms | 190,590 ms | 150,585 ms | 237 / 336 | 256,864 ms |
| 10.000 | 10% | 333 / 334 / 333 | 66,713 ms | 169,676 ms | 209,830 ms | 217 / 582 | 236,389 ms |
| 50.000 | 1% | 166 / 168 / 166 | 437,348 ms | 1.042,503 ms | 986,301 ms | 1.232 / 338 | 1.479,851 ms |
| 50.000 | 5% | 833 / 834 / 833 | 1.314,904 ms | 3.516,557 ms | 3.183,308 ms | 1.159 / 1.682 | 4.831,461 ms |
| 50.000 | 10% | 1.666 / 1.668 / 1.666 | 1.245,589 ms | 4.263,688 ms | 3.482,409 ms | 1.101 / 2.902 | 5.509,276 ms |

La tabla no muestra una mejora del tiempo total en ninguno de los nueve escenarios: el refresh indexa el dominio actual y el diff de fingerprints también tiene costo. A 1k el refresh aislado fue más rápido en 5%/10% y más lento en 1%; a 10k fue marginalmente más rápido solo en 1%; y a 50k fue más lento en las tres tasas. El conteo de candidatos equivalentes sí verificó la integridad del algoritmo, pero la reutilización no demuestra una optimización de rendimiento.

El RSS delta del benchmark principal fue **892.928 / 15.753.216 / 78.594.048 bytes** a 1k/10k/50k; preparación/normalización **63,220 / 618,175 / 2.476,070 ms** y blocking/puntuación **11,068 / 156,837 / 813,490 ms**. Para cada refresh y rebuild, RSS se muestreó cada 5 ms, como delta máximo observado del proceso respecto al RSS al inicio de esa operación: pares incremental/rebuild a 1k fueron **0/20.480, 20.480/0, 0/0 bytes**; a 10k **6.418.432/4.734.976, 1.855.488/1.404.928, 1.044.480/1.613.824**; a 50k **46.596.096/42.094.592, 38.096.896/34.357.248, 36.245.504/32.096.256**. Es una muestra del RSS del mismo proceso con allocator y objetos retenidos; no es una comparación de memoria aislada ni un límite máximo garantizado. Se omitieron 100k porque el MDM limita una ejecución a 50k registros.

### Experiencia de revisión y límites

La bandeja actual muestra los valores comparados, peso y puntuación por atributo, estrategia de blocking, campos ausentes, contradicciones, estado bloqueado y candidatos reutilizados; permite filtros por texto, estado, estrategia, fuente, contradicción y rango de puntuación. Toda sugerencia es revisable y las decisiones anteriores permanecen en la auditoría; no hay fusión automática. Se validaron visualmente estos flujos en la certificación Chromium local previa, incluida la decisión persistida tras reinicio.

Las colecciones usan paginación `offset` con orden determinista, no cursor; páginas pueden cambiar con escrituras concurrentes. Los filtros tipados están completos para candidatos, no son uniformes para auditoría, Golden Records, diccionario y todas las listas. Las decisiones históricas se consultan mediante auditoría, no una vista de historial unificada en cada registro. Se documentan como limitaciones conocidas y no se amplió esa superficie en Fase 6.3. Para grandes volúmenes o revisiones concurrentes, los cursores vinculados a empresa/proyecto/filtros/revisión y filtros tipados uniformes son trabajo necesario antes de un piloto amplio.

### Contratos funcionales previstos para Fase 7 (sin integración implementada)

La publicación actual crea una fuente derivada autorizada, versionada, con filas que exponen `master_id`, `mdm_domain_id`, `mdm_revision`, `mdm_status`, los atributos consolidados y `mdm_attribute_provenance`; la publicación conserva `source_id`, `dataset_version`, `row_count` y fingerprint semántico. Los futuros consumidores deben leer exclusivamente la fuente publicada con los controles de proyecto/empresa existentes, y no las tablas internas, archivos ni snapshots por rutas físicas.

- **Datos Lineal / Dashboard:** aceptar `project_id`, `domain_id`, `published_source_id` y revisión/fingerprint; usar `master_id` como identificador de dimensión estable, mostrar `mdm_status` y conservar el origen de cada atributo. Seleccionar explícitamente la publicación activa; no resolver candidatos ni aplicar reglas de supervivencia desde estos consumidores.
- **Proyectado / Forecasting:** registrar la revisión y fuente exactas usadas por un escenario; mapear claves operativas a `master_id` de forma explícita, conservar el código original como atributo de origen y rechazar un mapeo ambiguo o una publicación obsoleta. Una ausencia de match no debe transformarse en cero ni en asociación implícita.
- **AREX IA:** exponer un contrato de solo lectura y estructurado con dominio, revisión publicada, identificadores maestros, atributos autorizados, procedencia y relaciones etiquetadas (alias/equivalencia/OEM/sustitución/compatibilidad); excluir credenciales, rutas de almacenamiento y datos de otras empresas. Cualquier sugerencia requiere aprobación humana y no puede fusionar ni modificar MDM autónomamente.

Estos contratos son una guía, no endpoints ni cambios de esquema implementados en esta fase. Requieren autorización por empresa/proyecto, revisión de publicación y RLS aplicados en servidor, trazabilidad de la fuente/revisión usada y políticas de expiración/invalidación; no se reutilizarán cachés entre empresas.

### Estado de certificación Fase 6.3

La certificación PostgreSQL local/E2E se repitió: **3/3** pruebas opt-in pasaron; Chromium recorrió Consolidación/Análisis/MDM, no tuvo errores de página ni hosts Supabase remotos, y la recuperación fría, RLS/API multiempresa y limpieza pasaron. PostgreSQL confirmó cero proyectos/fingerprints/usuarios/logins temporales y dos empresas locales conservadas; `18011` quedó cerrado y `8010/8011` siguieron accesibles. Suite final: `py -3 -m pytest backend\tests -q` — **359 passed, 3 skipped, 7 warnings**; Node — **42/42 passed**; evaluación etiquetada y benchmark MDM ejecutados; `git diff --check` pasó sin errores de whitespace (solo avisos de conversión LF/CRLF). No hay muestras reales autorizadas ni un gold set empresarial representativo, por lo que la certificación estadística queda pendiente de un piloto con etiquetas de expertos, partición por entidad/fuente y tamaño acordado antes de ajustar umbrales. Fase 7 no se inició.

## Archivos

- Backend: `backend/api/routes/consolidation.py`, `backend/schemas/consolidation_mdm.py`, `backend/services/consolidation/mdm.py`, `backend/services/consolidation/mdm_storage.py`, `backend/services/consolidation/projects.py`.
- Persistencia: `supabase/migrations/20261220000100_master_data_management.sql`, `supabase/migrations/20261220000200_mdm_execution_lifecycle.sql`.
- Frontend: `frontend/native/js/modules/consolidation.js`, `consolidation-mdm.js`, `frontend/native/css/modules/consolidation.css`, `frontend/native/index.html`, `frontend/native/js/core/app.js`, `frontend/native/js/layouts/app-shell.js`, `frontend/native/js/modules/module-registry.js`.
- Validación: `backend/tests/test_consolidation_mdm.py`, `test_consolidation_mdm_api.py`, `test_consolidation_mdm_execution.py`, `test_mdm_accuracy_evaluation.py`, `test_consolidation.py`, `phase41_local_certification.py`, `mdm_benchmark.py`, `mdm_accuracy_evaluation.py`, `frontend/native/tests/consolidation-mdm.test.mjs`.

## Probar localmente

1. Utiliza exclusivamente el stack local; revisa/aplica la migración indicada arriba en la instancia aislada autorizada.
2. Configura `SUPABASE_URL`, `SUPABASE_ANON_KEY` y el DSN dedicado de PostgreSQL en un entorno de desarrollo aislado; no edites `.env` productivo.
3. Ejecuta desde `analizador_compra`: `py -3 -m uvicorn app:app --host 127.0.0.1 --port 8010 --reload`.
4. Autentica un usuario de prueba no superadministrador, abre Consolidación, guarda el proyecto como persistente y carga las fuentes autorizadas. En Datos Maestros crea el dominio, define clave estable y clave empresarial, previsualiza reglas, genera candidatos, revisa y decide manualmente. Resuelve conflictos antes de publicar.
5. Suite completa: `py -3 -m pytest backend\tests -q`; Node: `node --test frontend\native\tests\*.test.mjs infra\cloudflare.test.mjs infra\proxy.test.mjs`.
6. Certificación E2E (aplica migraciones solo al contenedor local, crea y limpia identidad/proyecto/datos sintéticos y reinicia únicamente `18011`): `py -3 backend\tests\phase41_local_certification.py`.
7. Exactitud etiquetada y benchmark: `py -3 backend\tests\mdm_accuracy_evaluation.py`; `py -3 backend\tests\mdm_benchmark.py`.
