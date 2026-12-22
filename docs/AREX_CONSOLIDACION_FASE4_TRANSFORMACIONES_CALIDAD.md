# AREX Analytics — Fase 4: Transformación y calidad

## Estabilización Fase 4.1

La Fase 4.1 completa la ejecución asíncrona controlada, las dependencias entre pipelines y la validación de integridad de snapshots. No inicia el motor analítico de Fase 5.

## Alcance implementado

La Fase 4 añade dos pestañas nativas dentro de Consolidación: **Transformación de Datos** y **Calidad de Datos**. Reutiliza el acceso autenticado a fuentes de `projects.py`, el almacenamiento transaccional de snapshots y la revisión optimista existentes. Las fuentes originales no se modifican; una ejecución correcta produce un dataset derivado, y una ejecución fallida no sustituye el último resultado correcto.

Las definiciones de pipelines y reglas se guardan en la metadata existente del proyecto (`pipelines` y `quality_rules`); no se añadió una tabla ni una migración SQL. Las operaciones de actualización comprueban la revisión del proyecto. Guardar una definición idéntica no consume una revisión.

## Funcionalidades

- Pasos declarativos ordenados, identificados, con nombre, parámetros, estado habilitado y versión de esquema. Se permite editar, desactivar, borrar y reordenar pasos; el guardado marca como desactualizado el resultado previo.
- Operaciones disponibles en el motor: `filter`, `sort`, `select_columns`, `rename_column`, `drop_columns`, `duplicate_column`, `cast_column`, `split_column`, `concat_columns`, `trim`, `lower`, `upper`, `replace_values`, `fill_null`, `drop_duplicates`, `drop_empty_rows`, `round`, `date_part`, `calculated_column`, `group_by`, `append` y `join`.
- La expresión calculada se interpreta mediante una lista permitida de nodos AST y funciones; no usa `eval`/`exec` ni ejecuta Python arbitrario. Se manejan nulos y división por cero; las conversiones numéricas aceptan separadores decimal y de miles explícitos. No se infieren números para códigos de producto.
- Joins `INNER`, `LEFT`, `RIGHT`, `FULL OUTER`, `LEFT SEMI` y `LEFT ANTI`, con hasta cinco claves compuestas. El prediagnóstico cuenta coincidencias y cardinalidad antes de materializar; claves nulas no coinciden. Una relación N:N se bloquea, y también los resultados que sobrepasen límites de filas, columnas, celdas o memoria estimada.
- Anexado por nombre con columnas ausentes en nulo; el anexado por posición exige confirmación explícita. No se deduplican registros automáticamente.
- Reglas configurables: obligatorio, único, rango, valores permitidos, longitud, patrón de texto seguro, fecha válida, comparación entre columnas y existencia en otra fuente. Los resultados incluyen ejemplos paginados y dimensiones de completitud, unicidad, validez, consistencia, integridad referencial y actualidad cuando la columna ya está tipada como fecha. No se calcula una puntuación global ni se atribuye exactitud respecto a la realidad.
- Al borrar una fuente, se invalidan los pipelines que dependían de ella; se conserva como desactualizado el último dataset derivado que todavía exista. Volver a ejecutar el mismo pipeline reemplaza el snapshot en el mismo identificador y conserva referencias consumidoras.

## API

Todas las rutas están bajo `/api/v1/consolidation/projects/{project_id}` y usan los controles de sesión, autorización de empresa y ámbito de proyecto existentes. Las respuestas y solicitudes principales tienen esquemas OpenAPI.

| Método | Ruta | Uso |
|---|---|---|
| `GET` | `/pipelines` | Definiciones y reglas de calidad, con revisión |
| `POST` | `/pipelines` | Crear pipeline |
| `PUT` | `/pipelines/{pipeline_id}` | Actualizar definición con `expected_revision` |
| `DELETE` | `/pipelines/{pipeline_id}?expected_revision=N` | Eliminar definición; impide borrar dependencias todavía usadas |
| `POST` | `/pipelines/{pipeline_id}/preview` | Ejecutar y devolver una página de hasta 200 filas, sin materializar |
| `POST` | `/pipelines/{pipeline_id}/execute` | Encolar ejecución; responde `202` con un `execution_id` |
| `GET` | `/executions/{execution_id}` | Consultar estado, progreso por pasos, resultado o error |
| `POST` | `/executions/{execution_id}/cancel` | Solicitar cancelación cooperativa |
| `POST` | `/joins/diagnose` | Diagnóstico exacto y limitado antes de combinar |
| `GET`, `PUT` | `/quality/rules` | Consultar y guardar reglas |
| `POST` | `/quality/run` | Análisis completo de la fuente y ejemplos paginados |

Una vista previa limita los bytes enviados al navegador, pero evalúa el pipeline completo en el servidor. Las ejecuciones completas se ejecutan como tareas FastAPI fuera del event loop. El progreso indica pasos completos y el paso actual; no estima el avance interno de una operación Pandas. La cancelación se observa entre pasos: una operación Pandas ya iniciada termina antes de detenerse. Una ejecución cancelada no publica datasets parciales.

## Persistencia y dependencias

- Se reutilizan `arex_agent.consolidation_projects`, `consolidation_sources` y sus snapshots binarios actuales; RLS y autorización no se deshabilitan.
- Los resultados de todas las dependencias recalculadas se preparan y publican en una única mutación transaccional. Conflictos de revisión, cambios de entradas, cancelación, error de serialización o error de persistencia revierten la publicación completa y conservan los últimos resultados exitosos.
- Los snapshots conservan manifiesto de tipos, SHA-256 del artefacto y huella semántica de columnas, tipos y valores. Parquet se relee y verifica antes de aceptarse; XLSX fallback también se verifica estrictamente. Si XLSX altera precisión/tipos, excede 64 MiB o sus límites de filas, columnas o longitud de celda, la materialización falla con error explícito.
- Los snapshots originales siguen en XLSX. Los datasets derivados prefieren Parquet cuando Arrow puede representar todos los tipos y el archivo queda bajo 64 MiB; ante incompatibilidad se verifica el fallback XLSX. La metadata incluye `artifact_format`, `artifact_sha256`, `semantic_sha256` y `dtype_manifest` para recuperar y validar el formato correcto tras un proceso frío.
- Cada proyecto está limitado a 40 fuentes, 50 pipelines, 200 reglas; cada pipeline, a 100 operaciones y 16 KiB de parámetros JSON por operación. El motor limita cada salida a 1.000.000 filas, 1.000 columnas, 5.000.000 celdas y 96 MiB aproximados; la persistencia conserva sus límites de snapshot por fuente/proyecto.
- El cálculo retiene hasta 128 MiB estimados de salidas del grafo (suma de `DataFrame.memory_usage`; no equivale al RSS total). Por proceso Uvicorn, el límite inicial es dos ejecuciones globales y una por empresa. Se configuran con `AREX_ETL_MAX_CONCURRENT_EXECUTIONS` (1–4) y `AREX_ETL_MAX_CONCURRENT_PER_COMPANY` (1–2). Son límites en memoria por proceso, no semáforos distribuidos para despliegues multiworker.
- Dependencia añadida: `pyarrow>=17,<27` en `backend/requirements.txt`; para reproducir RSS del benchmark se añadió `psutil>=5.9` a `backend/requirements-dev.txt`. En la medición local, Arrow fue `26.0.1`.

## Benchmark local observado

Comando: `py -3 -m backend.tests.transformation_benchmark --max-rows 100000`. Cada tamaño se ejecutó en un proceso Python aislado; los DataFrames sintéticos representan dos entradas, y lectura significa parsear CSV desde memoria, no leer disco. El benchmark midió transformación, preflight+join, calidad completa y serialización a XLSX/Parquet; **no** incluyó escritura PostgreSQL ni latencia de API. El pico RSS se muestreó cada 10 ms.

| Filas por tabla | Lectura ms | Transformación ms | Preflight + join ms | Calidad ms | Snapshot XLSX ms / bytes | Parquet ms / bytes | RSS pico bytes | RSS sobre base bytes |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1.000 | 2,86 | 7,62 | 34,65 | 9,54 | 98,91 / 26.370 | 27,88 / 10.453 | 134.045.696 | 9.318.400 |
| 10.000 | 10,19 | 4,19 | 80,47 | 11,60 | 500,45 / 218.319 | 23,09 / 72.415 | 146.464.768 | 21.860.352 |
| 50.000 | 48,44 | 12,33 | 434,38 | 41,79 | 2.338,44 / 1.082.144 | 42,27 / 345.331 | 211.341.312 | 86.564.864 |
| 100.000 | 82,75 | 20,39 | 995,59 | 79,12 | 5.157,60 / 2.160.986 | 63,96 / 667.689 | 294.875.136 | 170.389.504 |

En estos datos repetibles, Parquet ocupó menos espacio y serializó más rápido que el XLSX de referencia; esto justifica preferir Parquet **solo para derivados**, con fallback. No se midió DuckDB porque el paquete no está instalado; no se añadió ni se instaló durante la fase, por lo que no se afirma una comparación de motores. No se ejecutó el caso de 500.000 filas: el RSS pico llegó a 295 MB a 100k y, tras la validación, quedaban 897 MiB de RAM libre, un margen insuficiente para asumir un pico de 500k con seguridad.

### Concurrencia sintética Fase 4.1

Comando: `py -3 -m backend.tests.transformation_benchmark --rows 10000 --concurrency N --repeats 3`. Un worker es una tarea en un `ThreadPoolExecutor` dentro de un solo proceso Python, no un worker/proceso Uvicorn. Cada tarea crea dos CSV deterministas en memoria de 10.000 filas × 2 columnas, los parsea desde `StringIO`, calcula `DoubleAmount`, ejecuta prediagnóstico y `LEFT JOIN` por `SKU`, reglas requeridos/rango, y serializa a XLSX y Parquet; no lee disco ni usa API/PostgreSQL. Cada repetición lanza simultáneamente N tareas y espera a todas; son 3 lotes y, respectivamente, 3/6/12 trabajos totales. El tiempo por trabajo es el tiempo medio del lote dividido entre N; el throughput usa N × 10.000 filas de salida por el tiempo medio del lote. RSS es el pico agregado del proceso, muestreado cada 10 ms.

| Workers | Trabajos totales | Media de lote (ms) | Media por trabajo (ms) | Throughput de salida (filas/s) | RSS pico (bytes) | RSS sobre base (bytes) | Preflight + join medio por trabajo (ms) |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 3 | 4.769,43 | 4.769,43 | 2.097 | 156.184.576 | 31.612.928 | 247,78 |
| 2 | 6 | 2.439,76 | 1.219,88 | 8.198 | 175.611.904 | 51.015.680 | 187,72 |
| 4 | 12 | 4.781,65 | 1.195,41 | 8.365 | 208.191.488 | 83.132.416 | 382,14 |

Los ensayos usan el mismo código, tamaño y repeticiones, pero son procesos/comandos separados con solo tres lotes cada uno y no hubo control de carga/orden ni calentamiento; sirven como comparación descriptiva, no como una prueba estadística de escalabilidad. La memoria física total era 15.952 MiB; había 925,9 MiB libres al comenzar la primera medición y 1.064,8 MiB antes del ensayo de cuatro workers, por lo que las condiciones de memoria tampoco fueron idénticas. Los resultados no certifican capacidad de usuarios concurrentes ni límites distribuidos. No se ejecutó 500k por margen de memoria. DuckDB queda pospuesto a Fase 5 por instrucción de esta certificación: no se instaló ni comparó.

## Validación y limitaciones

- `py -3 -m pytest backend\tests -q`: **283 aprobadas, 2 omitidas, 0 fallos, 7 advertencias**. Las dos omitidas son las pruebas PostgreSQL opt-in en la ejecución general; ambas se ejecutaron por separado contra el DSN loopback dedicado y pasaron (**2/2**).
- Node: **14 aprobadas, 0 fallos** con pruebas de contexto empresarial, modelador, transformación/calidad y guard de rutas.
- `py -3 backend\tests\phase41_local_certification.py`: integración PostgreSQL local **2/2** y E2E Chromium autenticado completo aprobado. Se crearon seis fuentes, cinco pipelines de preparación más el consolidado, dos reglas de calidad, relación/modelo; el dataset final tuvo 3 filas. La UI cubrió Fuentes → Relaciones → Modelador → Transformación → Calidad, vista previa, ejecución/materialización, cambio de empresa y cancelación cooperativa.
- Tras reiniciar realmente el Uvicorn temporal autorizado en `127.0.0.1:18011`, se recuperaron estructura, revisiones y snapshots; SHA-256 de artefactos y huellas semánticas coincidieron. Una ejecución `pending` quedó `failed/server_restart` sin reanudación ni publicación parcial. La segunda empresa obtuvo `404`/`403` en lecturas, edición, ejecución, cancelación, reglas, preview, perfil y referencias a fuentes ajenas, antes y después del reinicio; RLS retornó cero proyectos/fuentes.
- Pruebas de atomicidad: error de serialización y error en pipeline dependiente conservaron el último resultado/hashes; la cancelación tras un paso no publicó resultados y no dejó snapshots huérfanos. Los snapshots Parquet se validaron en PostgreSQL, incluida precisión `Decimal` alta, Unicode, tipos, hashes y rechazo de artefacto alterado.
- Limpieza comprobada: cero proyecto/fuentes sintéticas, identidad, membresías y login PostgreSQL temporal; se conservaron las dos empresas de laboratorio. Ambos contenedores locales siguieron activos; no quedó listener en `18011`.
- Correcciones certificadas: el guard de autenticación ahora incluye `consolidacion-datos`; Parquet restaura extensiones `Float32`/`Float64` nullable; la UI ya no envía el `MouseEvent` como offset en vista previa ni Calidad. Se añadieron tests de regresión para rutas y callbacks.
- Las siete advertencias son ajenas a esta fase: una deprecación de Starlette/httpx, dos `SettingWithCopyWarning` en Edición de Datos y cuatro avisos de unidades genéricas `timedelta` en En Vivo.
- La UI muestra pipelines consumidores/dependientes y datasets derivados; al seleccionar un dataset derivado o usarlo en un join/anexado, el backend infiere la dependencia estable. El editor no permite crear dependencias arbitrarias sin referenciar datos. Los filtros de UI ofrecen una condición por paso; el motor admite varias condiciones `AND`/`OR` por contrato.
- La cancelación solo se observa entre pasos, no interrumpe una operación Pandas ya iniciada. Los límites de concurrencia son por proceso, no semáforos distribuidos; un despliegue multiworker requiere coordinador global.
- No existe una ruta API específica de descarga de snapshots/resultados; la API expone preview paginado y acceso de proyecto autorizado. Por ello no se afirma haber probado una descarga: se comprobó el `404` de preview del otro tenant y el aislamiento RLS directo de las tablas de snapshots.
- No se ejecutó benchmark de 500.000 filas ni se evaluó DuckDB; no se inició Fase 5. Las mediciones de concurrencia son sintéticas y no representan carga real de Uvicorn/PostgreSQL.

## Prueba local

1. Confirma que `supabase_db_agent-lab-20261217` y `supabase_auth_agent-lab-20261217` estén activos, publicados solo en loopback, y que las dos empresas locales de prueba existan con RLS habilitado.
2. Con autorización expresa para iniciar/reiniciar el proceso dedicado, ejecuta `py -3 backend\tests\phase41_local_certification.py`. El runner reserva `127.0.0.1:18011` y aborta si ya está ocupado; crea identidad y login temporales de mínimo privilegio, configura DSN/UUID solo en el entorno del proceso, ejecuta integración y E2E, reinicia únicamente el Uvicorn que inició y elimina sus recursos.
3. Para la regresión general usa `py -3 -m pytest backend\tests -q`; para Node, `node --test frontend/native/tests/company-context.test.mjs frontend/native/tests/consolidation-modeler.test.mjs frontend/native/tests/consolidation-transformations.test.mjs frontend/native/tests/route-access.test.mjs`.
4. Para repetir el benchmark de concurrencia: `py -3 -m backend.tests.transformation_benchmark --rows 10000 --concurrency 1 --repeats 3` (repetir con `--concurrency 2` y `4`). Para tamaños progresivos hasta 100k: `py -3 -m backend.tests.transformation_benchmark --max-rows 100000`.

La certificación no ejecutó migraciones, no contactó Supabase de producción, no modificó `.env`, no tocó empresas productivas y no hizo commit/deploy.