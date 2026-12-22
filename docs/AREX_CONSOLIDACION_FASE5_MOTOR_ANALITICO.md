# AREX Analytics — Fase 5: Motor analítico y capa semántica

## Estado de implementación

La Fase 5.3 amplía el recorrido analítico existente dentro de **Consolidación de Datos** con políticas semiaditivas, agregación independiente de múltiples hechos, claves estables, navegación jerárquica, subtotales recalculados, comparaciones temporales agrupadas, matrices con totales de backend y visualizaciones nativas SVG/KPI. La Fase 5.4 añade una biblioteca versionada de indicadores, ventanas móviles y drill-through paginado. Reutiliza autorización de fuentes, snapshots Parquet/XLSX y revisión optimista. No modifica Dashboard ni Proyectado, no ejecuta SQL arbitrario y no sustituye PostgreSQL.

La Fase 5.4 queda **certificada funcionalmente en desarrollo local**: suites backend/frontend, tres pruebas PostgreSQL opt-in, E2E Chromium autenticado, persistencia después de reinicio real, aislamiento y limpieza sintética aprobados. Pandas permanece como motor predeterminado; no se inició Fase 6 ni se tocó producción.

## Auditoría y decisiones

- `projects.py` y `storage.py` permiten recuperar fuentes autorizadas y guardar metadata versionada; el catálogo se guarda en `metadata.semantic_catalog` sin duplicar DataFrames ni snapshots.
- `modeler.py` y `relationships.py` ya conservan cardinalidad, estado de validación y dirección declarada. El planificador consume únicamente relaciones confirmadas con cardinalidad `1:1`, `1:N` o `N:1`, y exige una única ruta desde el hecho hacia cada dimensión.
- `transforms.py`, `executions.py` y los artefactos Parquet/XLSX siguen siendo responsables de transformación y materialización. El motor analítico solo consulta los datasets del proyecto; no publica derivados ni altera las fuentes.
- Se definió `AnalyticsExecutionAdapter` y `PandasExecutionAdapter`. DuckDB se evaluó en un entorno virtual temporal aislado; aunque aceleró este benchmark desde 50k filas, no se incorporó al backend ni a dependencias de producción porque la medición sintética no certifica el motor completo.
- No se añadió una migración PostgreSQL: el esquema actual almacena el catálogo, sus revisiones y consultas guardadas dentro de la metadata de proyecto.

## Arquitectura implementada

El código nuevo se organiza en `backend/services/consolidation/analytics/`:

- `catalog.py`: tabla semántica, dimensiones con clave opcional estable, jerarquías, medidas, calendario, consultas guardadas y validación de referencias circulares, monedas, unidades y políticas semiaditivas.
- `expressions.py`: gramática AST limitada y evaluador sin `eval`, `exec`, SQL o llamadas Python arbitrarias.
- `engine.py`: plan de consulta, búsqueda de rutas, proyección, filtros, joins dimensión-hecho, agregaciones independientes por hecho, semiaditividad, subtotales, matrices, comparaciones, rolling windows y drill-through separado por hecho.
- `indicators.py`: biblioteca estática versionada, disponibilidad/sugerencias explicables y compilación de mapeos confirmados a referencias `MEASURE()` dentro de la gramática existente.
- `adapters.py`: protocolo común y adaptador actual de Pandas.
- `temporal.py`: límites de ventanas temporales y atributos de calendario calculados sin modificar la fuente.
- `cache.py`: caché en memoria aislada por usuario, empresa, proyecto y revisión.

El plan devuelve las tablas y columnas usadas, relaciones elegidas, granularidad declarada, filtros y limitaciones detectadas. La ejecución carga las columnas necesarias, filtra temprano, excluye claves nulas del lado dimensión antes de los joins y confirma que la dimensión siga siendo única. Las expresiones se validan al guardar y planificar; el AST se reutiliza en memoria para no parsear de nuevo cada medida por grupo.

## Catálogo semántico y medidas

El catálogo permite clasificar fuentes como hecho, dimensión, puente, referencia, transaccional o sin clasificar; definir una granularidad descriptiva; asignar nombres amigables a columnas; y configurar dimensiones, jerarquías, calendario fiscal y consultas guardadas.

Una medida incluye identificador, nombre, expresión, tabla origen, categoría, tipo aditivo/semiaditivo/no aditivo, unidad, moneda, formato, decimales, política de nulos, estado y dependencias. Se detectan ciclos y dependencias inactivas. Una medida escalar puede combinar referencias a medidas agregadas de hechos diferentes; las columnas de fila dentro de una expresión cruzada se rechazan. Cada hecho se agrega por separado y los resultados se combinan por las claves de dimensiones conformadas, nunca mediante join directo entre hechos.

Funciones iniciales: `SUM`, `AVG`, `MIN`, `MAX`, `COUNT`, `COUNT_ROWS`, `COUNT_DISTINCT`, `MEDIAN`, `DIVIDE`, `IF`, `COALESCE`, `ABS`, `ROUND`, referencias a columnas (`COL("nombre con espacios")`) y referencias a medidas (`MEASURE("id")`). Las agregaciones anidadas están bloqueadas. `DIVIDE` devuelve nulo (o el valor alternativo explícito) si el divisor es cero o nulo. Para columnas textuales usadas directamente en `SUM`/`AVG`/`MEDIAN`, el motor hace conversión temporal exacta a `Decimal` solo si todos los valores son numéricos; rechaza nombres de columna identificadores conocidos y no modifica los snapshots. Números con separadores regionales deben convertirse explícitamente antes en el pipeline.

El total se recalcula sobre todas las filas del contexto y no se obtiene agregando porcentajes de filas. La prueba de regresión prevista compara 100/1.000 con 900/1.000 y espera margen total de 130/1.000 = 13%, no 25%. La precisión `Decimal` se serializa como texto para evitar redondeos implícitos en JSON.

### Granularidad, relaciones y monedas

- La granularidad del hecho queda declarada y se incluye en el diagnóstico. Consultas de varios hechos agregan cada fuente de medida independientemente, y solo combinan sus resultados por dimensiones con rutas confirmadas desde cada hecho. Una dimensión que no tenga ruta válida a cualquiera de los hechos bloquea la consulta; los grupos sin datos de un hecho se expresan como nulos.
- N:N, relaciones pendientes/inválidas, claves no únicas, rutas ambiguas, relaciones inactivas y relaciones con dirección no ejecutable se rechazan. Los joins son `LEFT` desde el hecho a una dimensión, con cardinalidad `many_to_one`; `1:1` también valida unicidad del lado de hechos.
- Los filtros nulos no coinciden con claves nulas del lado dimensión, en concordancia con SQL y sin el comportamiento de coincidencia nulo-nulo de Pandas.
- Las dependencias de medidas no pueden combinar monedas incompatibles sin conversión explícita. La unidad/moneda se declara a nivel de medida; aún no existe un catálogo físico de unidades por columna, por lo que la validación no puede inferir incompatibilidades ocultas dentro de una expresión basada directamente en columnas.
- Las medidas semiaditivas requieren política explícita: `first_non_null`, `last_non_null`, `opening_balance`, `closing_balance`, `as_of` o `snapshot_average`; clave temporal, claves de entidad simples/compuestas, dimensiones permitidas, alcance del snapshot y tratamiento de nulos/fechas ausentes. Los alcances son dentro del período, hasta el corte, fecha exacta o fecha global común. Los duplicados entidad-fecha se rechazan. `snapshot_average` es promedio aritmético de snapshots presentes, no promedio ponderado por tiempo; no permite arrastre de valores. `carry_forward` solo se admite dentro del período y toma el último snapshot previo para entidades sin uno en la ventana. `global_common_date` puede excluir entidades o rechazarlas según la política configurada. No se suman inventarios de períodos distintos.
- No se habilita propagación bidireccional general. La dirección bidireccional solo se admite para `1:1`; las relaciones declaradas con otra cardinalidad se bloquean.

## Inteligencia temporal

Se pueden definir dimensiones tipadas como fecha y un mes de inicio fiscal. Las ventanas implementadas son MTD, QTD de calendario, QTD fiscal, YTD calendario, YTD fiscal, mes anterior, trimestre anterior, últimos N días y últimos N meses. Los límites son inclusivos y se aplican solo a valores de fecha presentes en la fuente; no se generan filas calendario.

La consulta puede comparar explícitamente con período de igual duración, mes anterior (`MoM`), trimestre anterior (`QoQ`) o mismo período del año anterior (`YoY`). `equivalent_to_date` compara cortes equivalentes; `full_period` compara el intervalo completo y rechaza ventanas móviles ambiguas. La respuesta incluye totales y variaciones globales y por grupo. Grupos existentes solo en el período comparable se muestran con valor actual nulo. Si el denominador es cero o un período falta, la variación correspondiente es nula, no cero. `ytd` usa año calendario y `fiscal_ytd`/`fiscal_qtd` usan el inicio fiscal configurado.

La utilidad `calendar_attributes()` calcula año calendario, trimestre, mes, semana ISO, día, día de semana, año fiscal (etiquetado por año de inicio), mes fiscal y trimestre fiscal; aún no se materializa como dimensión persistente desde UI. Las jerarquías permiten subir/bajar nivel bajo demanda, filtran por clave estable y conservan los filtros activos. El rolling window acepta días o meses calendario, acumulado, suma, promedio, mínimo/máximo y TTM; itera períodos observados, no filas. `allow_partial_history`, `missing_period_policy` y `null_policy` controlan datos incompletos; no crea fechas ni convierte ausencias en cero. Los no aditivos se recalculan sobre el contexto de la ventana y los saldos semiaditivos siguen su política; la suma móvil de saldos queda bloqueada. No se inventan fechas para columnas `M12`…`M1`; requieren transformación temporal explícita.

## API

Todas las rutas están bajo `/api/v1/consolidation/projects/{project_id}` y reutilizan autenticación, contexto empresarial, autorización del proyecto, RLS en almacenamiento y control optimista de revisiones.

| Método | Ruta | Propósito |
|---|---|---|
| `GET` | `/analytics/catalog` | Leer catálogo semántico y revisión actuales |
| `PUT` | `/analytics/catalog` | Validar y guardar definiciones con `expected_revision` |
| `POST` | `/analytics/validate` | Crear plan y diagnosticar la consulta, sin ejecutarla |
| `POST` | `/analytics/query` | Ejecutar consulta paginada y devolver plan, resultados, totales y tiempos observados |
| `GET` | `/analytics/indicators` | Listar plantillas/categorías, estado de disponibilidad y sugerencias no confirmadas |
| `POST` | `/analytics/indicators/preview` | Validar mapeos y, si se entrega contexto de consulta, ejecutar preview no persistente |
| `POST` | `/analytics/indicators` | Guardar una medida nueva derivada de una plantilla con revisión optimista |
| `POST` | `/analytics/drill-through` | Revalidar contexto y devolver detalle paginado por hecho, sin unir hechos entre sí |
| `GET` | `/analytics/saved-queries` | Listar consultas guardadas |
| `POST` | `/analytics/saved-queries` | Validar y crear/actualizar consulta guardada |
| `DELETE` | `/analytics/saved-queries/{query_id}` | Eliminar consulta con revisión esperada |

Los contratos Pydantic aparecen en OpenAPI. La API no acepta SQL libre. La respuesta incluye `plan`, `records`, `total_rows`, `totals`, comparaciones agrupadas, rolling-window, matriz opcional y métricas observadas. Los subtotales de medidas simples `SUM(columna)` se agregan desde los grupos de detalle completos; los demás se recalculan semánticamente por contexto. No se agregan páginas ni se suman porcentajes/conteos distintos/saldos.

## Interfaz

La pestaña nativa **Análisis de Datos** contiene Explorador, Medidas, Biblioteca de Indicadores, Dimensiones y jerarquías, Inteligencia temporal, Consultas guardadas y Diagnóstico. El explorador permite seleccionar un hecho o todos los hechos, dimensiones con claves estables, filtros individuales, ventanas temporales, jerarquía, visualización, orden y paginación. Renderiza tablas, KPI y SVG para barras horizontales, columnas, líneas, áreas, barras agrupadas y apiladas (solo unidades compatibles); las selecciones de miembros pueden añadirse como filtros explícitos.

La matriz calcula totales por fila, columna y general en el backend; limita columnas a 40 y cada consulta a los límites del motor. El gráfico representa como máximo 40 grupos visibles de la página y advierte si existen grupos no mostrados; los totales/KPI siempre proceden del backend. KPI, gráficos, filas y celdas de matrices pueden iniciar **Investigar resultado**. El panel detalla cada hecho por separado, formula, contexto, filas, búsqueda, ordenamiento, selección de columnas y paginación; en medidas compuestas no simula una lista transaccional única. Las consultas guardadas conservan el objeto de consulta (dimensiones, medidas, filtros, tiempo, matriz, visualización y paginación) y no se ejecutan automáticamente al abrir la pestaña. El cambio de empresa/proyecto descarta los resultados de la vista anterior.

## Fase 5.4 — Biblioteca, rolling windows y drill-through

`indicators.py` define **57 plantillas del sistema**, agrupadas en Ventas, Finanzas, Inventario, Compras, Vendedores y Planificación. Cada ficha incluye ID/versión, fórmula y árbol estructurado, campos obligatorios, dependencias, granularidad, agregación, unidad/moneda, contexto temporal, política de nulos/división por cero, requisitos de calidad y limitaciones. Se incluyen, entre otras, margen ponderado desde sus componentes, ticket por transacciones distintas, costo promedio ponderado, EBITDA solo con sus partidas, rotación basada en costo de ventas, OTIF y métricas de pronóstico.

El endpoint devuelve estados y sugerencias por nombre/categoría; las sugerencias no se seleccionan automáticamente. El asistente requiere que el usuario mapee medidas semánticas activas y confirme nombre, unidad y moneda. Preview valida la versión actual y ejecuta el cálculo en backend con el contexto consultado; guardar crea una medida nueva en la revisión vigente y guarda su `system_template_id`, versión, mapeos y fórmula explicativa. Una plantilla no muta medidas existentes. Si el usuario edita posteriormente una medida generada, la UI la separa como medida de usuario y elimina su procedencia de plantilla para que no se presente como una definición del sistema.

Las fórmulas permitidas se compilan a `MEASURE()` y operadores existentes, nunca a código Python/SQL arbitrario. Se rechazan mapeos incompletos, monedas distintas, referencias inactivas, sumas/restas con unidades/monedas incompatibles y recombinación de balances semiaditivos sin política explícita. Los campos requeridos son medidas existentes; no se crean columnas sintéticas ni se calculan automáticamente definiciones empresariales que exijan datos de eventos, metas, transacciones, balances o supuestos que no estén disponibles. EBITDA, ROI, capital de trabajo, OTIF, exceso de inventario y stock de seguridad requieren esas entradas/reglas aprobadas. `MAPE` con real cero queda indefinido. Una plantilla con requisito ausente se conserva como no disponible/configurable, nunca produce un valor ficticio.

El campo `rolling_window` de `/analytics/query` soporta `rolling_sum`, `rolling_average`, `rolling_min`, `rolling_max`, `cumulative_sum` y `trailing_twelve_months`, con unidad calendario día/mes, corte, inclusión del período actual, historia parcial y política de períodos/nulos ausentes. La ventana calendario no equivale a N filas; TTM fuerza 12 meses. No materializa un calendario ni rellena huecos. Medidas no aditivas se recalculan sobre el intervalo; las medidas semiaditivas usan su política por entidad/fecha, y no se suman en rolling.

El endpoint de drill-through vuelve a cargar fuentes bajo el proyecto/empresa autorizados, reconstruye rutas confirmadas dimensión-hecho, vuelve a aplicar filtros y corte temporal, valida revisión y cardinalidad, y limita la consulta a 25 columnas visibles, 100 filas por página, 1.000.000 filas de origen y 128 MiB estimados. Para medidas semiaditivas solo presenta filas de snapshot verificables mediante `SUM(columna)` (o una referencia `MEASURE()` directa encadenada); duplicados entidad/fecha o trazabilidad no resoluble se bloquean. `columns_by_source` y `sort_by_by_source` permiten esquemas diferentes entre hechos. No hay descarga genérica de snapshots ni se exponen rutas físicas.

La optimización de subtotales reutiliza grupos de detalle completos únicamente para expresiones simples `SUM(columna)` aditivas sin dependencias. Ratios, conteos distintos, expresiones complejas y medidas semiaditivas conservan la reagrupación/re-evaluación semántica; una página nunca se usa para formar totales.

## Límites y seguridad

- Fuentes: máximo 1.000.000 filas por tabla consultada; máximo 12 tablas; máximo 10 dimensiones y 20 medidas por consulta; máximo 10.000 grupos; salida/página de hasta 200 grupos.
- El presupuesto de columnas proyectadas y resultado unido es 128 MiB por consulta, estimado por `DataFrame.memory_usage(deep=True)`; no representa RSS total ni incluye el coste de lectura del snapshot.
- Hasta dos consultas API simultáneas por proceso por defecto; `AREX_ANALYTICS_MAX_CONCURRENT_QUERIES` acepta valores 1–4. Es un semáforo local por proceso, no distribuido entre varios workers.
- Caché: TTL 90 s, máximo 64 entradas, máximo 1 MiB por entrada y 16 MiB aproximados en total. La clave incluye usuario, empresa, proyecto, revisión y consulta. Cambios del proyecto generan una revisión nueva; guardar el catálogo también limpia la caché en ese proceso.
- La ruta API solo obtiene fuentes mediante el servicio del proyecto autenticado. IDs de otras empresas no pasan la autorización/RLS existente. Las expresiones no pueden abrir archivos, acceder a red ni ejecutar código.
- Monedas distintas no se suman a través de dependencias de medidas. No hay conversión si no existe una tabla de tipos de cambio autorizada.
- La caché y el límite de concurrencia son por proceso; no se declaran garantías multiworker/distribuidas.

## DuckDB y rendimiento

`backend/tests/analytics_engine_benchmark.py` genera archivos Parquet temporales dentro del directorio de pruebas y los elimina al salir. Cada repetición mide lectura Parquet, filtro numérico/temporal, join muchos-a-uno, agregación familia/mes, `SUM`, `AVG`, `COUNT DISTINCT` y suma `Decimal`. Se usaron 1k, 10k, 50k y 100k filas, tres repeticiones y mediana; el RSS de proceso se muestreó cada 10 ms con `psutil`. DuckDB se ejecutó en `.venv-duckdb-eval`, con Python y paquetes analíticos compartidos de solo lectura y el motor instalado dentro del venv.

Medición observada: Windows 11 x64, Python `3.14.10`, Pandas `2.3.3`, PyArrow `26.0.1` y DuckDB `2.0.1` (wheel binaria `abi3`, sin compilación local). Los dos motores produjeron exactamente los mismos 360 grupos, claves y sumas `Decimal`; `SUM`/`AVG` float se compararon con tolerancia relativa/absoluta `1e-12`. No se registró RAM física total; los valores RSS son el proceso completo, no incremento aislado del motor.

| Filas | Pandas mediana ms | DuckDB mediana ms | RSS pico Pandas bytes | RSS pico DuckDB bytes | Grupos |
|---:|---:|---:|---:|---:|---:|
| 1.000 | 13,190 | 34,843 | 111.820.800 | 146.558.976 | 360 |
| 10.000 | 34,460 | 38,301 | 144.465.920 | 160.436.224 | 360 |
| 50.000 | 133,758 | 49,895 | 191.053.824 | 196.202.496 | 360 |
| 100.000 | 255,568 | 52,097 | 238.374.912 | 252.444.672 | 360 |

DuckDB fue más lento en 1k y 10k, y 2,7× / 4,9× más rápido en la mediana a 50k / 100k en este único workload; su RSS de proceso máximo fue 5,1 / 14,1 MB mayor en esos tamaños. La evidencia justifica conservar un adaptador opcional para experimentación, pero no adoptarlo como motor de producción: no se midieron consultas de AREX, múltiples hechos, cargas concurrentes, API, memoria incremental aislada, caché de aplicación fría/caliente ni operaciones de todo el motor. `backend/requirements.txt` no incorpora DuckDB.

## Benchmark Fase 5.3

`backend/tests/analytics_phase53_benchmark.py` genera frames in-memory, desactiva caché y mide agregación múltiple de hechos, cierre semiaditivo, YoY agrupado, subtotales y matriz. Tres repeticiones por escenario; tabla con mediana wall-clock y RSS pico muestreado cada 10 ms a lo largo de los escenarios por cada tamaño. No usa API, PostgreSQL, Parquet, DuckDB ni E/S de archivos. Entorno: Windows x64, Python `3.14.10`, Pandas `2.3.3`, AMD64; memoria disponible al inicio del lote completo: aproximadamente 1,15 GB.

| Filas de Ventas | Multihecho ms | Snapshot ms | YoY agrupado ms | Subtotales ms | Matriz ms | RSS pico bytes | RSS delta bytes |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1.000 | 46,782 | 67,842 | 40,387 | 70,602 | 80,062 | 97.468.416 | 1.880.064 |
| 10.000 | 56,886 | 137,740 | 77,841 | 209,885 | 92,483 | 103.923.712 | 4.726.784 |
| 50.000 | 64,170 | 217,932 | 104,473 | 611,320 | 174,981 | 127.823.872 | 20.410.368 |
| 100.000 | 148,804 | 475,917 | 133,468 | 1.423,027 | 145,180 | 152.514.560 | 36.446.208 |

“Subtotales” produce 121/1.021/5.021/10.021 filas estructuradas (detalle + subtotal por familia + total general); el límite interno de 10.000 grupos aplica a las filas detalle y la API pagina el conjunto expandido. Las comprobaciones calculadas independientemente confirmaron ventas y compras sin multiplicación, saldos al cierre, comparaciones por familia, total de matriz y estabilidad entre repeticiones. RSS delta es pico del proceso menos baseline observado en ese lote, no memoria incremental aislada ni una cota para concurrencia.

Para medir la optimización de subtotales de Fase 5.4 se repitió exactamente el mismo benchmark, datasets, 3 repeticiones y hardware (Pandas, frames in-memory, sin API/PostgreSQL). A 100k filas la mediana de subtotales bajó de **1.423,0 ms** a **729,9 ms** (48,7% menos en este caso sintético), mientras los subtotales siguen distinguiendo `SUM` simple de medidas semiaditivas/no aditivas. Nuevas medianas por tamaños: 1k **14,2 ms**, 10k **88,7 ms**, 50k **496,4 ms**, 100k **729,9 ms**; RSS delta del lote por tamaño: 1,8 / 4,1 / 18,7 / 31,7 MB. No se extrapola a cargas concurrentes ni a una API real.

## Archivos

- Modificados para Fase 5.4: `backend/services/consolidation/analytics/{engine,catalog}.py`, `backend/api/routes/consolidation.py`, `backend/schemas/consolidation_analytics.py`, `backend/tests/test_consolidation_analytics.py`, `backend/tests/phase41_local_certification.py`, `frontend/native/js/modules/{consolidation,consolidation-analytics}.js`, `frontend/native/css/modules/consolidation.css`, `frontend/native/tests/consolidation-analytics.test.mjs` y este documento.
- Añadido `backend/services/consolidation/analytics/indicators.py` con 57 definiciones versionadas del sistema.
- Añadido `backend/tests/analytics_phase53_benchmark.py` para las cinco consultas sintéticas de esta fase.
- También modificados en la implementación inicial: `backend/api/routes/consolidation.py`, `backend/config.py`, `backend/services/consolidation/projects.py`, `frontend/native/js/modules/module-registry.js`, `frontend/native/js/layouts/app-shell.js`, `frontend/native/js/core/app.js`, `frontend/native/css/modules/consolidation.css` y `frontend/native/index.html`.
- No hay migración SQL ni cambio de dependencias de producción.

## Verificación y comandos locales

Validación final ejecutada en entorno local aislado:

- Suite backend: **327 aprobadas, 3 opt-in omitidas por el run general, 0 fallos, 7 advertencias**; pruebas analíticas dirigidas **44/44**.
- Node: **36 aprobadas, 0 fallidas** (29 frontend nativas y 7 infraestructura).
- Integración PostgreSQL opt-in local: **3/3 aprobadas**. E2E Chromium autenticado: seis fuentes, preview/guardado de indicador, rolling, drill-through; reinicio real del Uvicorn dedicado; **0 errores de página y 0 hosts Supabase remotos**.
- Aislamiento negativo API/RLS antes y después del reinicio aprobado para lectura, escritura, ejecución, cancelación, dependencias y drill-through desde la segunda empresa. Catálogo, medida versionada, consulta rolling guardada y resultado se recuperaron/reprodujeron; ejecución interrumpida marcada `failed/server_restart`.
- Benchmark Fase 5.3 repetido: 1k/10k/50k/100k; mediana subtotales 14,2/88,7/496,4/729,9 ms; RSS delta 1,8/4,1/18,7/31,7 MB. Reducción de subtotal a 100k frente a la medición base: 48,7%; no se extrapola a producción.
- Exactitud: ventas 10.000 unidades, compras 10 unidades sin multiplicación; YoY 0% por familia; inventario al cierre 8 unidades con snapshots por producto; matriz paginada total 10.000; drill por FamilyID devolvió SKU `000001`. Los hashes de snapshots se mantuvieron exactos.
- Proyecto de certificación `f94b42d7-6d4b-43de-844a-88f22e5f978b`: tras cleanup, cero proyectos/fuentes/Auth/logins temporales; dos empresas sintéticas locales conservadas y puerto `18011` detenido.
- No se contactó Supabase de producción, ejecutaron migraciones, modificaron credenciales, commits ni despliegues. `git diff --check` pasó sin errores de whitespace; Git solo informó conversiones LF/CRLF. Las 7 advertencias son Starlette/httpx, `SettingWithCopy` y `NumPy timedelta`.

Desde `analizador_compra`, en un entorno local autorizado y aislado:

```powershell
py -3 -m pytest backend\tests\test_consolidation_analytics.py -q
py -3 -m pytest backend\tests -q
node --test frontend\native\tests\*.test.mjs infra\cloudflare.test.mjs infra\proxy.test.mjs
py -3 backend\tests\analytics_phase53_benchmark.py --sizes 1000,10000,50000,100000 --repeats 3
py -3 backend\tests\phase41_local_certification.py
```

El harness `phase41_local_certification.py` requiere Docker Desktop con el stack local aislado y puerto `18011` libre. Crea y limpia una cuenta Auth y un login PostgreSQL efímeros; el reinicio limitado a ese Uvicorn requiere autorización explícita. El entorno DuckDB es temporal y no altera el Python global ni `requirements.txt`.

Para repetir únicamente la comparación opcional DuckDB en PowerShell:

```powershell
py -3 -m venv --system-site-packages .venv-duckdb-eval
.\.venv-duckdb-eval\Scripts\python.exe -m pip install --only-binary=:all: duckdb==2.0.1
.\.venv-duckdb-eval\Scripts\python.exe -m backend.tests.analytics_engine_benchmark --sizes 1000,10000,50000,100000 --repeats 3
Remove-Item -Recurse -Force .venv-duckdb-eval
```

Para ejecutar AREX localmente, configura solo variables del entorno de desarrollo y usa `py -3 -m uvicorn app:app --host 127.0.0.1 --port 8010 --reload`. No es necesario aplicar migraciones para el catálogo semántico.

## Limitaciones vigentes y condiciones de escalamiento

1. La biblioteca entrega plantillas versionadas, pero no sustituye políticas contables ni puede inferir campos/eventos ausentes. Los mapeos son medidas preexistentes; ciertos indicadores configurables requieren preparar primero datos/medidas base. Los períodos comparables de crecimiento deben mapearse explícitamente.
2. `snapshot_average` sigue siendo promedio aritmético de snapshots presentes, no promedio ponderado por tiempo. El drill-through semiaditivo se limita a `SUM` directo verificable/una cadena `MEASURE()` y bloquea duplicados entidad/fecha.
3. Las ventanas rolling trabajan con períodos observados y no generan calendarios; períodos faltantes pueden omitirse o bloquearse según configuración. No incluyen agregación rolling de snapshots semiaditivos por suma.
4. Drill-through devuelve hechos separados, limita columnas y filas y no ofrece descarga/exportación. No hay descargas de resultados analíticos ni exportación de matriz.
5. DuckDB solo se midió en benchmarks sintéticos; no se ejecutó una comparación completa de los 57 templates con DuckDB ni hay adaptador de producción. Pandas permanece como predeterminado.
6. La caché y el límite de consultas simultáneas son por proceso; faltan coordinación distribuida y estudios de carga representativos. El benchmark de RSS es pico observado, no memoria incremental aislada ni capacidad concurrente.
7. El catálogo no tiene una API separada para identificar semántica obsoleta por cambios de fuente/medida. Se conserva revisión optimista global. La coordinación distribuida de caché/concurrencia, la integración con Dashboard/Proyectado/AREX IA y DuckDB en producción quedan fuera de la certificación local y son condiciones para fases/escalamiento posteriores.