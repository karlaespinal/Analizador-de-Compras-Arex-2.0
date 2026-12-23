# AREX Data Intelligence Engine · Auditoría integral del motor analítico

**Corte del 23 de diciembre de 2026 · Consolidación de Datos · Fases 1 a 7.5**

Repositorio local `analizador_compra`, HEAD `03ed58e` (Agregar nuevos proceso de Consolidado). Se evaluó el árbol de trabajo, incluidos cambios locales anteriores de privacidad, Dashboard y Consolidación. El historial de `backend/services/consolidation` disponible en esta copia se concentra en ese commit. Las fases se reconstruyen a partir de los documentos y del código presente, sin presumir una versión desplegada por cada fase.

## 1. Decisión ejecutiva

**Mantener la pausa de nuevas funcionalidades. No certificar el flujo completo ni promover esta revisión.** La carga y la confirmación funcionan en el laboratorio con los cuatro libros originales. El primer guardado del proyecto devuelve **HTTP 422**. Si se pierde el proceso o vence el borrador antes de persistirlo, no hay una copia recuperable en PostgreSQL. La transacción fallida dejó cero filas de ese proyecto. No se encontró pérdida de una versión ya guardada.

| Prioridad | Hallazgo | Consecuencia y alcance |
|---|---|---|
| P0 · D | Tres fuentes con fechas no sobreviven a la comprobación de ida y vuelta del snapshot XLSX | Bloquea el guardado del conjunto entregado. Reproducido en API y Chromium. |
| P1 · A | Mensaje genérico de Supabase, sin correlación con una petición original disponible | Enmascaramiento demostrado. Llamada y causa originales pendientes. El 422 anterior tiene otro origen. Si la indisponibilidad afecta a todos los proyectos, escalar a P0. |
| P1 · E | Una revalidación automática cambia `none` a `single` | Puede habilitar una ruta de consulta que el analista excluyó explícitamente. |
| P1 · B | Las siete evidencias manuales se inicializan en cero | La pantalla comunica incompatibilidad aunque las claves coincidan. |
| P1 · F | No hay denominadores dinámicos explícitos general, filtrado y de grupo | Una división por la misma medida del grupo devuelve 100 % por artículo. Riesgo de decisión comercial. |
| P1 · G | Sin exportación directa de la consulta o del pipeline y con Resultados deshabilitado | El paso 14 del flujo solicitado no puede completarse dentro de Consolidación. |
| P1 · H | Paridad de producción, privacidad y despliegue sin verificar | Dos migraciones y código de privacidad aún sin seguimiento en Git. Un paquete incompleto no reproduce este laboratorio. |
| P2 · C | Aviso de duplicados en la clave del lado muchos | Las 282 repeticiones válidas pueden inducir una eliminación de ventas legítimas. |
| P2 · I | Caché de proyectos sin desalojo LRU efectivo, escrituras completas y límites por proceso | Riesgo de saturación, conflictos de revisión y latencia. No se midió capacidad máxima. |
| P2 · J | Integración incompleta de operaciones MDM, diagnósticos y asistente | Hay rutas sin control directo, flujos probados solo con dobles y carencias de trazabilidad. |
| P3 · K | Copia de interfaz desactualizada y aviso de obsolescencia de TestClient | Dificultan interpretar el sistema y mantener las pruebas. |

**Conciliación.** El motor devolvió 8 227 200 RD de ventas y 3 036 480 RD de margen bruto en 288 filas. Los seis importes por artículo coinciden con pandas. Una variante de laboratorio con fechas ISO permitió comprobar reinicio, recuperación, aislamiento entre dos empresas, publicación local, Dashboard y despacho de la herramienta de AREX. La publicación fue exclusivamente un registro de prueba en PostgreSQL local, sin despliegue externo. No se certifican la aplicación completa, la autenticación de producción ni las respuestas de un modelo de lenguaje real.

## 2. Alcance, método y estados

- Se respetó el frontend nativo HTML/CSS/JS, FastAPI, pandas, NumPy y PostgreSQL. Referencias de montaje en `backend/main.py:76-108` y `frontend/native/js/modules/module-registry.js:11`. No se usó la interfaz React histórica como evidencia de esta pantalla.
- Documentación contrastada en `docs/AREX_CONSOLIDACION_POSTGRESQL.md`, `AREX_CONSOLIDACION_FASE2.md`, `FASE3_MODELO_VISUAL`, `FASE4_TRANSFORMACIONES_CALIDAD`, `FASE5_MOTOR_ANALITICO`, `FASE6_MASTER_DATA_MANAGEMENT`, `FASE7_1_MODEL_REGISTRY`, `FASE7_2_DASHBOARD_INTELLIGENCE`, `FASE7_3_PROCUREMENT_INTELLIGENCE`, `FASE7_4_PREDICTIVE_INTELLIGENCE`, `FASE7_5_AI_INTELLIGENCE` de la misma serie, más `AREX_CLOUDFLARE.md`. No se localizó una entrega 7.0 independiente.
- Laboratorio Supabase local identificado por los scripts de certificación, Auth y PostgREST en loopback 54321, PostgreSQL 17 en 54322. No se utilizó la otra instancia de 5433. Uvicorn dedicado en 18011. Python 3.14.10, FastAPI 0.168.0, pandas 2.3.3, NumPy 2.5.5, psycopg 3.3.9 y PyArrow 26.0.1. Sin instalar dependencias, cambiar el código de aplicación ni ejecutar migraciones.
- Se usaron identidades sintéticas, membresías de laboratorio, sesión Auth con aceptación de privacidad de prueba y login temporal limitado, sin superusuario ni BYPASSRLS. Preparación y retirada de fixtures acotadas a recursos creados por las ejecuciones. Consultas de catálogo de solo lectura. Operaciones funcionales por API con sesión ordinaria o runtime restringido. Sin alteración de RLS, datos preexistentes, Cloudflare ni Git remoto.
- Los resultados de pruebas históricas documentadas no se suman a los de esta auditoría. **V** significa operativa y verificada en el alcance indicado, **P** parcialmente operativa, **I** implementada pero no integrada directamente, **N** no implementada en el alcance, **E** con errores y **NV** no verificable por falta de requisitos o acceso. Una V de componente no certifica la fase.

### Estado por fase e inventario

| Fase | Estado | Funcionalidad y evidencia | Limitación |
|---|---|---|---|
| 1 · Ingesta y proyectos | E | V alta, inspección, selección de ocho hojas, perfil individual, XLSX y CSV. V lectura de XLSM sintético sin VBA. P enlace a Datos Lineal y persistencia. | D bloquea los originales. NV libros reales con macros, fechas regionales diversas y concurrencia al límite. |
| 2 · Relaciones | E | V detección, manual simple, validación, confirmación y eliminación en laboratorio. V componente de claves compuestas y cuatro cardinalidades. P rechazo y edición. | B, C y E. La cobertura parcial puede ser válida según contrato. |
| 3 · Modelador | P | V dos tablas, arista confirmada, maximización, clasificación, guardado y recuperación en variante. P disposición estrella, ramas de copo de nieve, revisión de claves y diagnósticos. | Sin prueba visual exhaustiva de grafo complejo. Las claves sugeridas no crean PK/FK físicas. No hay propagación BI general en el lienzo. |
| 4 y 4.1 · ETL y calidad | P | V ejecución trim, preservación de original y recuperación de derivada en variante. V pruebas de DAG, cancelación, reversión y snapshot. P resto de editor y reglas. I diagnóstico de join independiente. | N exportación directa y catálogo independiente de revisiones navegables del pipeline. |
| 5 · Motor semántico y extensiones | P | V catálogo, medidas, seis agregaciones, margen, filtros, agrupación, caché y resultados del caso. P jerarquías, calendario, comparaciones, consultas guardadas, matrices, inventario, múltiples hechos e indicadores. | F y G. No se validaron todas las combinaciones de moneda, calendario y filtro en navegador. |
| 6 · Datos maestros | P | V en pruebas de componente normalización, candidatos, bloqueo, supervivencia, diccionario, huellas incrementales y cancelación. P revisión, miembros, vínculos, auditoría y publicación. | Falta ciclo real completo con conflictos del libro 05, permisos, reinicio y consumo. I actualización PUT de entrada de diccionario. |
| 7.1 · Registro | P | V borrador, validación sin bloqueantes, publicación v1 local y lectura tras reinicio. P archivo, desactualización, segunda versión, consumo en Datos Lineal y Proyectado. | El escenario publicado aisló una única relación confirmada. No se publicó el proyecto con propuestas pendientes. |
| 7.2 · Dashboard | P | V consulta autenticada sobre v1 y rechazo de otra empresa. P widgets, filtros compartidos, guardado, navegación y detalle. | Falta validar todas las visualizaciones y sus totales tras reabrir cada definición. |
| 7.3 · Compras | P | V pruebas de reglas de corte, duplicados, evidencia de mapeo y pipeline de abastecimiento. P publicado → validación → cálculo → ajuste → plan. | No se repitió la certificación de escenarios de compra con datos propios ni se emitieron órdenes. |
| 7.4 · Predicción | P | V pruebas de horizonte, holdout sin fuga, métricas, estacionalidad, intermitencia, abstención e intervalos. P ejecución persistida y consumo. | NV exactitud futura real y calibración con histórico empresarial. No se extrapola desde fixtures. |
| 7.5 · AREX AI | P | V herramientas de catálogo y análisis con publicación real de laboratorio. P orquestación, selección semántica, voz, permisos y propuestas. | NV conversaciones con proveedor real. N streaming incremental completo y recuperación duradera del diálogo. Véase §8. |

## 3. Incidencias A, B y C

### A · Supabase no disponible · P1 · NV para el incidente histórico, E en observabilidad

**Conclusión.** No se pudo atribuir el texto comunicado a una caída de Supabase, una migración ausente o un permiso concreto. No hay en la evidencia entregada petición original, hora correlacionada, código HTTP, identificador de solicitud, modo de almacenamiento ni SQLSTATE de aquel servidor. El cliente de laboratorio sí pudo autenticar, acceder a la empresa y persistir datos compatibles. La configuración local de ejecución habitual apunta fuera del laboratorio. No se consultó ese destino por no estar identificado como desarrollo aislado. No se accedió a la sesión personal del usuario.

**Trayecto de una acción.** Sea `P = /api/v1/consolidation/projects/{project_id}` y `R = P/relationships/{relationship_id}`.

1. `frontend/native/js/services/api-client.js:50-84` construye Authorization y ámbito de empresa. `backend/security.py:17-77` verifica bearer con Auth y recibo de privacidad. `backend/api/routes/consolidation.py:111-138` invoca la comprobación de empresa. `backend/services/projected_settings.py:27-76` usa el cliente Supabase con token del usuario, RPC `es_miembro_empresa`, membresía activa y rol admin_empresa o analista para escribir. Sin empresa se usa el ámbito personal. Un token ausente/inválido, un recibo pendiente o una membresía insuficiente se investigan separadamente de un error SQL.
2. `POST P/relationships` propone y valida. `POST R/validate` vuelve a leer ambas fuentes y **escribe** el estado de validación. `POST R/decision` con `{"decision":"confirm"}` revalida y confirma. El rechazo usa `reject`. Véanse rutas 199-222, 397-511 y `projects.py:790-858`. El navegador ejecuta después `GET P/relationships` en cada acción. El manejador general presenta el error de cualquiera de las llamadas encadenadas en el mismo panel, JS 580-596, 1318-1321, 1418-1430, 1468-1496.
3. En proyecto temporal, `projects.py:240-255` incrementa la revisión en memoria. La comprobación de Auth, privacidad y empresa sigue activa. En persistente se ejecuta `storage.save_project` con control de versión. El botón de guardado inicial hace `POST P/save` y varias recargas, JS 750-762. `projects.py:257-284` devuelve el estado si ya era persistente. La llamada posterior a save no prueba por sí sola una nueva escritura.
4. `backend/services/arex_agent/storage.py:14-93` usa psycopg y QueuePool, no el cliente REST, para el almacenamiento privado. Pool 4 + 4, espera y conexión de 5 s, límite por sentencia de 6 s, rol local `arex_agent_runtime`, actor y ámbito de transacción, `access_level()` y bloqueo asesor por ámbito. La salida correcta confirma y la devolución al pool revierte transacciones pendientes. El código distingue colisión única (409) y privilegio insuficiente (403). Convierte otros errores psycopg o timeout del pool en `StorageError` 503 con el texto exacto reportado y `from None`. Eso oculta el encadenamiento normal de la excepción al consumidor.
5. `backend/main.py:82-84` expone el texto si recibe directamente StorageError. En cambio, `backend/services/consolidation/storage.py:360-365,449-451,490-493` busca el atributo detail, ausente en ese StorageError, y sustituye el mensaje por uno de guardado, recuperación o listado. Así, el texto exacto comunicado puede proceder de otra operación, otra capa o una revisión anterior. No permite identificar por sí solo el endpoint.

**Prueba de discriminación sin tocar la base.** En TestClient aislado, identidad simulada, dos CSV de tres y dos filas, conexión sustituida en memoria por una excepción `UndefinedTable` con SQLSTATE 42P01. Se forzó solo en este doble el atributo de almacenamiento persistente para comprobar la traducción. No se retiró ninguna tabla ni se simuló que la base real careciera de ella.

| Situación | Observado |
|---|---|
| Transacción inferior con excepción inyectada | StorageError 503 «Supabase no disponible. Revisa la conexión y la migración de AREX.» El contexto interno conservaba 42P01. |
| Validar y confirmar en memoria con el mismo doble SQL | 200 y 200. No se ejercitó Auth real en este ensayo. |
| Validar y confirmar con rama persistente forzada | Ambos 503 «No se pudo guardar el proyecto en PostgreSQL. Revisa la migración y el acceso multiempresa.» |
| Listado con el doble | 503 «No se pudo listar los proyectos persistentes en PostgreSQL.» |
| Laboratorio real con fechas ISO, proyecto persistente | Validación y decisión 200. Tras reinicio continuaba confirmada. |

**Cómo cerrar A.** Correlacionar el primer fallo de Red con registros de FastAPI, pool y PostgreSQL de la misma revisión. Solicitar únicamente hora/zona, método, ruta parametrizada, respuesta sanitizada, tipo de proyecto, estado de la sesión y empresa seudonimizada. No recopilar tokens, cookies, DSN o un HAR sin depurar. Identificar SQLSTATE y clase de excepción antes de ambas traducciones. Distinguir conexión/TLS, saturación del pool, límite por sentencia, catálogo inexistente, violación de integridad y política. Revisar el proyecto de Auth frente al destino PostgreSQL y el login de aplicación con acceso mínimo. No elevar privilegios ni relajar RLS. No aplicar migraciones basándose solo en el aviso.

### B · Componentes al 0 % · P1 · E

Mismo par y mismos datos. La detección automática dio confianza 100/100 y los siete componentes en 1,0. Se retiró únicamente esa sugerencia de prueba para permitir el alta manual, porque `projects.py:802-811` impide repetir la misma combinación orientada. En la manual, confianza nula y banda manual, la API devolvió siete 0,0. Chromium mostró los siete 0 %. La cobertura independiente era 1,0 por filas y por valores.

| Componente | Automática | Manual JSON → pantalla | Interpretación correcta de la manual actual |
|---|---:|---:|---|
| value_match | 100 % | 0 → 0 % | No puntuado |
| referential_integrity | 100 % | 0 → 0 % | No puntuado |
| uniqueness | 100 % | 0 → 0 % | No puntuado |
| semantic_compatibility | 100 % | 0 → 0 % | No puntuado |
| header_similarity | 100 % | 0 → 0 % | No puntuado |
| type_compatibility | 100 % | 0 → 0 % | No puntuado |
| pattern_compatibility | 100 % | 0 → 0 % | No puntuado |

Origen en `backend/api/routes/consolidation.py:205-222,429-431`. La rama manual fabrica un diccionario con ceros para todas las ponderaciones. El validador de claves no devuelve puntuaciones que los sustituyan. La automática simple sí utiliza `score_single_relationship`. Contrato numérico en `backend/schemas/consolidation.py:220,341`. JS 1455-1456 itera el objeto y convierte cada valor con Number. Devolver null sin cambiar esa conversión también pintaría 0 %. Propuesta pendiente de autorización: representar ausencia o estado «No evaluado», conservar cero numérico genuino y diferenciar validación de confianza. Para compuestas no extrapolar la puntuación de una sola columna. Considerar los registros manuales históricos sin reescribirlos a ciegas.

### C · Duplicados esperados · P2 · P

`Articulo_ID` tiene seis códigos distintos y 288 ocurrencias en Ventas. El exceso es 288 − 6 = **282**. Hay **0 filas completas duplicadas** según pandas, seis claves únicas en Artículos, 288 coincidencias, cero huérfanas y cero nulos en ambos extremos. `risk_of_multiplication=false`. No corresponde eliminar filas. La advertencia «La clave de origen tiene 282 duplicados» es cierta en sentido aritmético, pero omite el papel de ese lado en N:1.

Pruebas directas de `validate_key_relationship` sin cardinalidad impuesta, `backend/services/consolidation/relationships.py:127-166,462-545`.

| Origen → destino | Observada | Válida | Riesgo | Lectura |
|---|---|---|---|---|
| 1,2 → 1,2 | 1:1 | Sí | No | Ambas claves únicas |
| 1,2 → 1,1,2 | 1:N | Sí | Sí | La expansión izquierda es posible. No equivale a una dimensión única. |
| 1,1,2 → 1,2 | N:1 | Sí | No | Repetición esperada de la FK |
| 1,1,2 → 1,1,2 | N:N | No | Sí | Propuesta revisable, confirmación bloqueada |
| 1,2,3 → 1,4 | 1:1 | Sí | No | Cobertura 33,3333 %. La validez estructural no asegura integridad referencial completa. |

La validación exige coincidencias positivas y cardinalidad compatible, no cobertura del 100 %. Una clave duplicada del lado que debía ser único cambia la cardinalidad y una declaración incompatible se rechaza. Para importes, `analytics/engine.py:1619-1656` excluye nulos de la dimensión, corta claves repetidas del lado derecho y comprueba también la izquierda en 1:1. Falta definir por negocio cuándo la cobertura parcial debe bloquear publicación. El perfil de filas completas y el conteo de claves necesitan etiquetas separadas.

## 4. Hallazgos adicionales reproducidos

### D · Guardado de fechas XLSX · P0 · E

1. Importar los cuatro archivos 01 a 04 de `Pureba Consolidado`, ocho hojas, encabezado 1, nombres archivo · hoja. Crear y confirmar Ventas.Articulo_ID → Articulos.Articulo_ID, N:1, single. Pulsar Guardar proyecto.
2. `POST P/save` devuelve 422 «El formato de snapshot perdería valores o precisión; se rechazó la materialización». La consulta del catálogo de proyectos por el UUID sintético devolvió cero filas tras el fallo. Se pudo seguir trabajando en el borrador temporal.
3. Repetir por hoja con el lector de ingesta y `_snapshot_artifact`. Los cinco maestros pasaron. Fallaron Ventas.Fecha (288), Inventario.Fecha_Corte (24), Compras.Fecha_Orden (24) y Compras.Fecha_Estimada_Llegada (24).
4. Ejemplo de la primera fila, `Timestamp('2024-01-08 00:00:00')` frente a `datetime.datetime(2024, 1, 8, 0, 0)`. La fecha lógica coincide en ese ejemplo. La columna object conserva el dtype externo y cambia la clase escalar. La huella etiqueta Timestamp de forma especial y datetime por su clase. El rechazo no demuestra pérdida monetaria ni corrupción de PostgreSQL.

Cadena en `backend/services/consolidation/ingestion.py:132-151` (calamine con alternativa openpyxl), `storage.py:60-112,114-165,292-303` (etiqueta de valor, huella, XLSX con openpyxl, preferencia Parquet para derivadas o Decimal). Probar equivalencias controladas sin omitir la comprobación de integridad, incluidos hora, zona, precisión subsegundo, nulos, texto, decimales y compatibilidad con huellas antiguas.

**Control experimental.** Se abrieron copias en memoria con openpyxl, convirtiendo exclusivamente celdas datetime a texto ISO de fecha y formato General. No se alteraron los libros originales. Un primer control reescrito con inferencia de pandas produjo 14 sugerencias y alta manual 422 por claves incompatibles. La lectura inferida devolvía 101 en lugar de 000101. Se descartó esa variante para comparar importes. La copia que preservó formatos de identificador produjo las 17 sugerencias esperadas y guardó. El uso de fechas de texto solo aísla el defecto, no valida el calendario tipado después de reiniciar.

### E · El filtro se restablece al validar · P1 · E

Sobre la sugerencia automática simple de ventas y artículos, `PATCH R` con `{"filter_direction":"none"}` devolvió 200 y none. Tras `POST R/validate` 200, `GET P/relationships` devolvió single para el mismo identificador. `relationships.py:304-321,435-459` devuelve una sugerencia con dirección single. La validación automática en rutas 206-214 mezcla el resultado completo y `projects.py:844-852` aplica update al objeto existente. La ruta de confirmación reutiliza el cálculo. Probar también both, redetección, edición de claves y consistencia de confianza e identificador. Este ensayo demuestra el cambio tras validate, no todos esos efectos adicionales.

## 5. Pruebas de extremo a extremo y conciliación

### Alcance y reproducción

Desde la raíz del repositorio, las pruebas base usaron `python -B -m pytest -p no:cacheprovider -q --tb=no -rs` sobre archivos de `backend/tests` con prefijos test_consolidation, test_ai75, test_arex, test_dashboard_intelligence, test_projected_procurement, test_projected_published, test_predictive, test_model_registry, test_mdm, test_local_preflight y test_test_environment. El aislamiento de `conftest.py:10-85` bloquea el DSN ordinario y las claves externas. **284 aprobadas, 3 omitidas, 1 aviso** en 59,50 s. Aviso de obsolescencia del uso de httpx con Starlette TestClient.

En otra ejecución, solo `test_consolidation_postgres_integration.py:47,290,665`, con integración opt-in, DSN de prueba loopback y usuario sintético con dos empresas. **3 aprobadas en 4,25 s**. Total de ambas selecciones, **287 casos aprobados**. Comprueban rol y políticas de almacenamiento, recuperación fría, separación de empresas, DAG, atomicidad, snapshots y revisión del catálogo. No se ejecutó toda la suite del repositorio.

Para los recorridos se reutilizaron selectivamente los auxiliares de `backend/tests/phase41_local_certification.py:135-161,174-253,269-355,1200-1238,2029-2084`. No se ejecutó su rutina de migración. Se adaptaron las peticiones en memoria para el recibo de privacidad del usuario sintético y los libros de prueba. Las ejecuciones reconstruyen los siguientes pasos. La UI se montó en Chromium en una página local mínima con módulos nativos y red limitada a Uvicorn local. Se usó un token obtenido de Auth en el laboratorio. No cubre escribir credenciales en el formulario de entrada, navegar por todo el shell ni Cloudflare.

| Paso | Resultado y evidencia | Estado |
|---|---|---|
| 1. Crear | Auth sintética, aceptación 200, alta 201. Empresa de trabajo admin_empresa y otra empresa analista. | V |
| 2. Importar | Inspección 200, fuentes 201. Ventas 288, Artículos 6, Clientes 8, Vendedores 4, Proveedores 4, Almacenes 2, Inventario 24, Compras 24. | V |
| 3. Detectar | 200, 17 propuestas. Ventas → Artículos alcanzó 100. Sin activación automática. | V |
| 4. Manual | Tras retirar la propuesta equivalente del proyecto sintético, alta 201. En el recorrido de navegador se creó directamente. | V alta, E evidencia |
| 5. Validar | 200, valid=true. Lectura posterior 200. Cobertura 288/288 y 6/6. | V |
| 6. Confirmar | 200, confirmed. Chip Confirmada en Chromium y recarga 200. | V |
| 7. Guardar | 422 original reproducido por API y navegador. 200 con copia ISO. En esa copia se repitieron validate y decision ya persistentes, ambos 200. | E |
| 8. Modelar | GET/PUT/GET 200. Guardar Ventas como fact y Artículos como dimension. Render del modelo recibido, dos tarjetas y una arista, maximización efectiva. | V en variante |
| 9. Transformar | Pipeline de trim de Articulo_ID sobre ventas. Terminó completed en borrador y variante. En esta última se recuperaron nueve fuentes. | V |
| 10. Catálogo | GET y PUT con expected_revision, dimensiones sku y fam en Artículos y medidas en Ventas. Validación del plan 200. | V |
| 11. Ventas | POST analytics/query 200 con fact_source_id de Ventas y dimension_ids=[sku]. Seis grupos y totales conciliados. | V |
| 12. Participación | Cálculo de contraste con constante y mismo contexto. Véase F. | P |
| 13. Filtros | eq 000101 y combinación in [000101,000102] más ne 000102 devolvieron 720 000, 48 filas, un SKU. Repetición sin filtro registró hit. | V en estos casos |
| 14. Exportar | Ninguna ruta de exportación de Consolidación en OpenAPI ni descarga de resultados en los módulos nativos revisados. No se sustituyó con un CSV generado por el auditor. | N |
| 15. Reiniciar | Parada y nuevo arranque del Uvicorn dedicado, nuevo inicio de sesión Auth. No se reinició PostgreSQL. | V |
| 16. Recuperar | Variante ISO, nueve fuentes, dos tablas de diseño, relación confirmada y mismos totales. En ejecución separada con una sola relación se publicó v1 local y se recuperó su huella. | P |
| 17. Aislamiento | Mismo usuario en segunda empresa, 404 al consultar el proyecto y 404 al consultar el Dashboard publicado. Prueba de otro propietario y de solo lectura con fixtures. | V en muestras, P matriz completa |

### Conciliación numérica · F

Lectura de referencia de 01_Ventas.xlsx con pandas y Articulo_ID como texto, agrupación directa sin uniones. Para códigos numéricos con formato de presentación, respetar el ancho del libro. El archivo 06_Control_Validacion_NO_CARGAR.xlsx se leyó fuera de AREX, nunca se cargó. El archivo 05 es un conjunto negativo y no se mezcló con estas ventas.

| SKU | pandas RD | Motor RD, copia ISO | % del total de 24 meses, referencia | RD 2025, pandas y control |
|---|---:|---:|---:|---:|
| 000101 | 720 000 | 720 000 | 8,75146 | 360 000 |
| 000102 | 920 400 | 920 400 | 11,18728 | 553 800 |
| 000103 | 972 000 | 972 000 | 11,81447 | 486 000 |
| 000201 | 1 612 800 | 1 612 800 | 19,60327 | 806 400 |
| 000202 | 3 354 000 | 3 354 000 | 40,76721 | 1 367 400 |
| 000301 | 648 000 | 648 000 | 7,87631 | 324 000 |
| **Total** | **8 227 200** | **8 227 200** | **100** | **3 897 600** |

El total de ventas original también dio 8 227 200. El oráculo 2025 se cotejó por separado, sin atribuirlo a una ejecución fiscal de la aplicación. Fechas originales del 08/01/2024 al 22/12/2025. El control separa 4 329 600 en 2024 de 3 897 600 en 2025. El redondeo de cada porcentaje puede introducir centésimas de milésima en la suma.

| Expresión de prueba | Motor | Contraste |
|---|---:|---|
| SUM(Venta_Neta_RD) | 8 227 200 | Diferencia 0 |
| AVG(Venta_Neta_RD) | 28 566,666666… | SUM / 288 |
| COUNT(Venta_ID) | 288 | Sin multiplicación de filas |
| COUNT_DISTINCT(Articulo_ID) | 6 | Seis códigos |
| MIN / MAX de Venta_Neta_RD | 11 250 / 94 600 | Iguales a pandas |
| SUM(Venta_Neta_RD) − SUM(Costo_Venta_RD) | 3 036 480 | Coste independiente 5 190 720 |

**Participación.** Se ejecutó `100*SUM(Venta_Neta_RD)/8227200` como control de denominador fijo. Para 000101 dio 8,7514585764 % incluso filtrando a ese artículo. `100*SUM(Venta_Neta_RD)/SUM(Venta_Neta_RD)` dio 100 % para esa fila incluso sin filtro. La aritmética es coherente con ambas expresiones. La primera queda obsoleta al cambiar el conjunto de referencia. La segunda calcula una identidad. Ninguna ofrece por sí sola el selector de contexto solicitado.

- Total general de referencia del caso, 8 227 200. Eliminar solo los filtros analíticos definidos por el indicador. Nunca quitar el ámbito de empresa o la autorización.
- Total filtrado con 000101 como único artículo, 720 000. Su participación en esa selección es 100 %. Con los dos primeros SKU sería 720 000 / 1 640 400.
- Total del grupo, conservar la familia o padre y retirar solo el desglose de artículo. Oráculo por familia, sumar ventas por familia con maestro único y dividir cada artículo por su familia. Falta probar esta semántica dinámica en AREX. Definir cero, ausencia, devoluciones y redondeo.

`analytics/indicators.py:59,104` exige una medida de referencia en sales.share y seller.share. No retira filtros automáticamente. `analytics/expressions.py:21-24,55-149,214-248` valida el lenguaje de medidas. `analytics/engine.py:1129-1170,1239-1258` recompone subtotales y totales de matriz, lo cual no implica que una fórmula pueda cambiar su propio contexto. La prueba de moneda exacta y ratios no aditivos en `test_consolidation_analytics.py` reduce el riesgo, sin demostrar redondeo de todas las celdas JS, mezclas de divisas ni exportación.

## 6. Controles técnicos y riesgos transversales

### Ingesta, memoria y persistencia

- `ingestion.py:17-25,83-95,115-149,152-185,190-228`. Diez archivos por carga, 20 MiB por archivo y 50 MiB totales, 128/256 MiB descomprimidos y 3 000 entradas por Excel. Hasta 250 000 filas, 250 columnas y 40 selecciones. V CSV en TestClient conservó 001, 001, 002. V XLSM mínimo construido en memoria con tipo de contenido macroEnabled, sin macros, conservó 001 y 7. Las pruebas de encabezado 2 y relleno numérico están en `test_consolidation.py:47,108,134,166`. NV fórmulas sin caché, VBA real, regiones mixtas y pico de memoria. Las comprobaciones de dimensiones tras leer no acotan por sí mismas el pico de materialización.
- `projects.py:25-31,106-133,175-238,286-302`. TTL deslizante temporal de 30 minutos. Cuatro temporales por propietario, 24 proyectos en memoria, 40 fuentes por proyecto, 96 MiB por dataframe, 256 MiB por proyecto y 768 MiB globales. Hay ordenación por uso, sin expulsión LRU al alcanzar la cuota en create_project. El conteo global incluye persistentes, no caducan como temporales y la carga fría tiene comprobaciones de memoria propias. P2 probar aperturas sucesivas, tamaño agregado, expiración, proyectos entre réplicas y proceso largo.
- `storage.py:18-20,212-233,251-365,368-402,404-451`. Cinco millones de celdas, 64 MiB por snapshot, 128 MiB por proyecto y cuota persistente de 20 por usuario. Verificación de artefacto y huella semántica. Al guardar una mutación completa se eliminan y reinsertan las fuentes y relaciones dentro de la transacción del proyecto. El cambio solo de metadatos tiene otra ruta. Riesgo de coste y contención en validar o confirmar una sola relación. El timeout es por sentencia, no una medición de la duración del flujo. No se probó escritura simultánea entre réplicas.
- `analytics/cache.py:14-64` sí implementa TTL de 90 s y LRU, 64 entradas, 1 MiB por entrada y 16 MiB totales. Prueba de ámbito, revisión y acierto. Falta carga multiworker y medición real del consumo. `analytics/engine.py:32-35` limita a un millón de filas, 128 MiB, 10 000 grupos y 12 tablas.

### Modelado, ETL, calidad y datos maestros

- `modeler.py:25-90,137-208` detecta ciclos estructurales, ciclos de filtro y ambigüedad. No todo ciclo estructural invalida el modelo. `analytics/engine.py:71-124` usa relaciones confirmadas, omite none, bloquea ambigüedad y orientación insegura, y restringe both a 1:1. La nota de `consolidation-modeler.js:445` sobre inexistencia de propagación requiere matiz frente al planificador. El lienzo no es una simulación de filtros arbitrarios. Falta recorrer copo de nieve de varios saltos, cambios de dirección tras persistencia y eliminación de relaciones con consultas dependientes.
- `transforms.py:14-28,227-303,418-590` y `consolidation-transformations.js:3-38` exponen 22 operaciones, entre ellas conversión, limpieza, reemplazos, nulos, deduplicación, separación, concatenación, anexado, joins y agrupaciones. Nueve tipos visibles de calidad incluyendo obligatorio, unicidad, rango, regex, fecha, comparación y existencia. Evidencia parcial de edición, no se ejercitó cada combinación. Límites de 100 pasos, 5 millones de celdas, 96 MiB por resultado y 128 MiB por grafo.
- `executions.py:24-26,119-240,255-280` utiliza trabajos locales, concurrencia predeterminada dos global y uno por empresa, cancelación cooperativa y detección de interrupción. Las pruebas de transformación cubren dependencias topológicas, ciclo rechazado, no mutación de originales, publicación sin resultados parciales y reversión al fallar persistencia. Falta matar un servidor en mitad de una ejecución real y comparar revisiones. Una revisión optimista y un snapshot publicado no equivalen a historial de edición del pipeline.
- `mdm_jobs.py:21-77`, rutas de Consolidación 1340-1565 y 1579-2180. Pruebas de normalización, claves estables, conflictos críticos, diccionario, procedencia del valor sobreviviente, cancelación, bloqueo de candidatos y equivalencia incremental. Falta medir precisión y exhaustividad con 05 y 06, verificar duplicados esperados, restaurar una revisión manual y comprobar que una publicación fallida no deja huérfanos en PostgreSQL real.

## 7. Matriz de endpoints y componentes

Prefijo común `/api/v1`. C corresponde a `/consolidation/projects`, P a C/{project_id}, R a P/relationships/{relationship_id}, D a P/mdm/domains/{domain_id}, M a `/consolidation/models/{model_id}`. Se agrupan rutas con el mismo recurso. Las líneas backend corresponden a `backend/api/routes/consolidation.py` y las JS a `frontend/native/js/modules/consolidation.js`, salvo nombre explícito. «I» significa que no se encontró invocación directa en la interfaz inspeccionada, aun cuando una respuesta agregada suministre información equivalente.

| Recurso y método | Backend | Integración nativa | Estado |
|---|---|---|---|
| GET/POST C, GET P, POST P/save | 225-264,296-308 | 647-655,707-760,784 | V creación y lectura, E guardado D |
| PATCH/DELETE P | 265-295 | Selector 723-765 sin editar/eliminar proyecto | I |
| POST P/sources/inspect, GET/POST P/sources, DELETE P/sources/{id} | 606-669,655 | 957,1055,1211 | V carga, P baja |
| GET P/sources/data-lineal, POST P/sources/from-dataset | 575-605 | 1103-1114 | P |
| GET P/sources/{id}/preview y /profile, POST P/profile | 670-730 | 1165-1170,1582-1590 | V individual, I masivo |
| POST P/relationships/detect, GET/POST P/relationships | 358-456 | 1318-1430 | V detección, E puntuación manual |
| POST R/validate y R/decision, PATCH/DELETE R | 457-574 | 1468-1496,1558-1575, consolidation-modeler.js | V confirmación y eliminación, E revalidación de dirección, P rechazo |
| GET/PUT P/model, POST P/model/validate | 309-357 | 150-164,1526-1596, consolidation-modeler.js | V layout en variante, P diagnóstico |
| GET/POST P/pipelines, PUT/DELETE /{pipeline_id}, POST /{pipeline_id}/preview y /execute | 743-859 | 181,654,1630-1680, consolidation-transformations.js | V ejecución simple, P edición completa |
| GET P/executions/{id}, POST /{id}/cancel | 860-887 | 545-562,1663 | V consulta, P cancelación |
| POST P/joins/diagnose | 888-904 | Sin invocación directa localizada. El servicio ETL sí evalúa el join. | I |
| GET/PUT P/quality/rules, POST P/quality/run | 905-958 | 674,1711-1720, consolidation-transformations.js:414 | P. GET dedicado I, se cargan con pipelines |
| GET/PUT P/analytics/catalog, POST /analytics/validate y /analytics/query | 959-970,1106-1175 | 201,480-505,824, consolidation-analytics.js:1132 | V caso de ventas |
| GET/POST P/analytics/indicators, POST /indicators/preview y /drill-through bajo analytics | 971-1105 | 217,427-474 | P |
| GET/POST P/analytics/saved-queries, DELETE /{query_id} | 1176-1247 | 510-525 | P. GET dedicado I, catálogo alternativo |
| GET/POST P/mdm/domains, PUT D, POST D/preview | 1579-1662 | 372-384,1911, consolidation-mdm.js | P |
| GET/POST D/runs, GET /runs/{id}, POST /cancel, GET /candidates, POST /candidates/{id}/decision | 1663-1849 | 265,315,402,1890-1944 | P |
| GET D/golden-records y miembros, PATCH de atributos, DELETE de miembro | 1850-1941 | 316,350-363,1964-1987 | P |
| GET/DELETE relaciones MDM, GET/POST/PUT/DELETE diccionario | 1942-2056 | 317-318,1991-2007 | P. PUT de entrada existente I |
| GET D/audit, POST D/publish, GET D/publication | 2057-2180 | 319,2013 | P |
| GET /consolidation/models, POST /models/projects/{project_id} bajo consolidation, GET M y POST validate/publish/archive | model_registry.py:51-165 | 2035-2137, consolidation-model-registry.js | V creación, validación y publicación de prueba. P archivo |
| GET M/versions, /versions/{v}, /context, /sources y preview, POST consume de fuente | model_registry.py:166-266 | 2051-2057, data-lineal.js:330-417 | V versión, P consumo, I contexto dedicado en este flujo |
| GET /dashboard/models y versiones, POST query y drillthrough de versión | dashboard.py:90-177 | dashboard-intelligence.js:812-870,937-938,1059 | V query, P detalle |
| GET/POST /dashboard/saved y GET/PUT/DELETE /saved/{id} bajo dashboard | dashboard.py:178-246 | dashboard-intelligence.js:910,968-998 | P |
| GET /projected/published-models, versiones, sugerencias y preview, POST validate/calculate/adjust/export de Proyectado | projected.py:82-162,207-266,303,383 | projected.js:212-259,520-549,1199 | P. Exportar Proyectado no exporta la consulta de Consolidación |
| POST /projected/results/{id}/plans, GET /projected/plans y /{id} | projected.py:394-406 | procurement.js:75-120 | P |
| GET /dashboard/forecast/predictive/context, POST preview y runs, GET runs y detalle | forecasting.py:112-143 | predictive.js:5,134-146,180 en adelante, projected.js:703 | P |
| POST /arex/chat/stream, voice/transcribe, projected/preview, actions/{id}/apply, DELETE actions/{id}, undo | arex.py:92-378,450 | arex-chat.js:303-358,484-543,622-764,978-1000 | P |
| GET /arex/configuration, history y capabilities, POST preferences, test y reports/pdf, DELETE session-key, PUT capabilities | arex.py:379-505 | Configuración y chat de AREX, fuera del editor de relaciones | P contratos, NV proveedores reales |
| GET /privacy/status y POST /privacy/accept | privacy.py:27-39 | components/privacy-gate.js, services/api-client.js:80 | V aceptación sintética |
| Resultados y descarga de ETL o consulta | Sin operación de exportación específica en OpenAPI de Consolidación | 26,799-844,2147-2178, pestaña con active=false | N |

## 8. AREX AI y fases avanzadas

**Ensayo adicional real en el laboratorio.** Con otra identidad sintética y las ocho hojas en variante ISO, se eliminaron exclusivamente las 17 propuestas generadas en este proyecto de prueba, se creó una manual y se confirmó. Se aisló la publicación del modelo de dos tablas sin el pipeline de la prueba de recuperación. Registro local 201, validate 200 válido sin bloqueantes, publish 200 aceptando advertencias de laboratorio. Tras reiniciar y reautenticar, GET de v1 devolvió 200. Dashboard recibió el hash de la instantánea y produjo totales iguales a los de la consulta original. Otra empresa obtuvo 404.

En un proceso de prueba con el mismo login restringido y ámbito, se enlazó el contexto a esa versión y se ejecutó el despachador real de `backend/services/arex_tools.py`. Se contaron 47 herramientas. `catalogo_publicado` devolvió siete medidas y `analizar_publicacion` devolvió seis grupos, ventas 8 227 200, media 28 566,6666…, 288 filas, seis distintos, mínimo 11 250, máximo 94 600 y margen 3 036 480. La consulta la proporcionó el auditor mediante identificadores válidos. **No se midió interpretación libre del lenguaje ni exactitud del texto generado**. Tampoco se ejercitó reautorización HTTP del chat en este despacho directo.

| Área 7.5 | Estado | Evidencia y trabajo pendiente |
|---|---|---|
| Selección de versión, medidas y dimensiones | V resolución de referencias, P selección natural | `arex-chat.js:303-319,677-706`, `arex_agent/business.py:14-59`. El usuario elige publicación y versión. El vínculo incluye rol, empresa y modo. NV desambiguación de «ventas», «rentabilidad» y «total» por proveedor real. |
| Consulta y explicación | V cálculo de herramienta, P explicación | `intelligence.py:44-76,149-199` valida AnalyticsQueryRequest, medidas activas, hasta 20 registros y offset acotado. Detalle individual reservado para UI. Se calculan datos en el motor. No existe una prueba de que cada frase o cifra de la prosa se derive de ellos. |
| Planes, pronósticos, dashboards, duplicados y sugerido | P | `intelligence.py:79-138,149-201` verifica referencia y entrega resúmenes o procedencia. Pendientes pruebas integradas con planes y predicciones persistidos, conflictos de versión, explicación financiera independiente y límites de paginación. |
| Seguridad y propuestas | P | `arex.py:104-126,317-353`, `registry.py:161-225`, `proposals.py:341-400`. Reautorización cuando el contexto la proporciona, bloqueo de herramientas ajenas a publicación, propuesta y confirmación separadas. Pendiente probar en sesión real cambio de rol, doble envío, caducidad y desafío de voz. |
| Lenguaje y proveedores | P adaptadores, NV servicio real | `providers.py:28-138`, `backend/tests/test_ai75.py:84-128,194-242,307-316`. Pruebas controladas de consulta, rechazos y navegador con transporte simulado. Sin enviar datos a Gemini, OpenAI ni Claude. No hay tasa demostrada de acierto o de invención. |
| Trazabilidad | P | `audit.py:10-32`, `registry.py:168-171,220-225`, `arex.py:189-234`. Correlación por solicitud, herramienta, estado, publicación y tiempos con historial condicionado por política. Falta reconstruir una conversación real completa y comprobar atribución de cada cifra a filtros, moneda, período y versión. |
| Streaming, voz y continuidad | P / N | SSE de eventos y cancelación de recepción. `orchestrator.py:34-45` limita duración y pasos. No se evidencia corte absoluto de una llamada síncrona, streaming nativo de todos los tokens o audio incremental, ni recuperación duradera del chat. Vinculación local hasta 4 096 conversaciones. |
| Protección de datos | P | `orchestrator.py:12-27,59-70` filtra y limita campos. Las etiquetas de grupos pueden identificar entidades. Revisar consentimiento, minimización, proveedor de respaldo y salida de información antes de un piloto real. |

Riesgo de alucinación residual. La validación de herramientas no valida el lenguaje final. Pruebas de aceptación pendientes con preguntas ambiguas, cifra inexistente, cambio de empresa, indicador inactivo, ausencia de evidencia y fallo del proveedor. Comparar la consulta elegida, el resultado y la narrativa contra una referencia congelada. Una respuesta con cifra sin soporte debe fallar la evaluación. La documentación de 7.5, líneas 5, 32, 36 y 96, también señala límites de certificación, streaming y tipado de salidas.

## 9. Supabase, migraciones y compatibilidad

La configuración del repositorio y el laboratorio son destinos distintos. En la raíz se detectaron SUPABASE_URL y SUPABASE_ANON_KEY presentes. En backend/.env también están presentes AREX_AGENT_DATABASE_URL y AREX_AGENT_REQUIRE_DATABASE=1. El DSN y las URL habituales son externos. No se imprimieron secretos ni se probó su vigencia. No había una fuente asociada al IDE. El laboratorio identificado por los scripts se verificó directamente en Docker con consultas de catálogo de solo lectura. No se inspeccionó producción.

**Desarrollo local, 16 versiones registradas de 16**, incluidas las dos de privacidad presentes solo en el árbol local. No se detectó una versión de archivo pendiente en ese laboratorio. Las 23 tablas de arex_agent y las ocho de public observadas tienen RLS activo. Se contabilizaron 47 políticas en arex_agent. El opt-in verificó para las tres tablas de Consolidación políticas read SELECT y manage ALL, actor y scope, comprobación de nivel de acceso y WITH CHECK de escritura. Referencias SQL en `20261217000100_arex_agent.sql:5-31` y `20261217000200_consolidation_storage.sql:4-77` y siguientes. Las operaciones de runtime se autorizan por propietario y ámbito. No asumir que todos los miembros de la misma empresa comparten todos los proyectos.

La matriz indica dependencias funcionales principales y orden de revisión, no necesariamente claves foráneas. Las versiones 7.5 reutilizan 06 y 11–14 según herramienta, sin una migración separada para conversaciones. El estado **NV** en producción implica que se desconoce tanto si está aplicada como si el objeto es compatible.

| Nº | Archivo en supabase/migrations | Módulo | Requiere | Tablas y funciones declaradas | Desarrollo local | Producción |
|---|---|---|---|---|---|---|
| 01 | `20261126000100_auth_multiempresa.sql` | Identidad y empresas | auth.users | public.roles, public.empresas, public.perfiles, public.empresa_usuarios, public.suscripciones, public.preferencias_usuario, public.es_superadministrador, public.es_miembro_empresa, public.es_admin_empresa, public.provisionar_usuario_arex, public.sincronizar_email_perfil_arex, public.administrar_miembro_empresa | Registrada, nombres presentes | NV |
| 02 | `20261126000200_contexto_usuario.sql` | Contexto de usuario | 01 | public.obtener_contexto_usuario | Registrada, nombres presentes | NV |
| 03 | `20261201000100_panel_control_superadmin.sql` | Panel y bloqueo | 01–02 | public.panel_control_listar_usuarios, public.panel_control_validar_cambio_bloqueo, public.arex_usuario_actual_bloqueado | Registrada, nombres presentes | NV |
| 04 | `20261211000100_contexto_incluye_bloqueo.sql` | Contexto con bloqueo | 02–03 | public.obtener_contexto_usuario | Registrada, nombres presentes | NV |
| 05 | `20261214000100_preferencias_apariencia.sql` | Apariencia | 01 | public.preferencias_apariencia | Registrada, nombres presentes | NV |
| 06 | `20261217000100_arex_agent.sql` | Runtime y bitácora | 01, Auth, roles SQL | arex_agent.capabilities, arex_agent.events, arex_agent.commits, arex_agent.actor, arex_agent.scope, arex_agent.access_level | Registrada, nombres presentes | NV |
| 07 | `20261217000200_consolidation_storage.sql` | Fases 1–5, proyectos y relaciones | 06 | arex_agent.consolidation_projects, arex_agent.consolidation_sources, arex_agent.consolidation_relationships | Registrada, nombres presentes | NV |
| 08 | `20261218000100_company_membership_blocked_users.sql` | Membresías y bloqueo | 01, 03 | public.administrar_miembro_empresa | Registrada, nombres presentes | NV |
| 09 | `20261220000100_master_data_management.sql` | Fase 6, dominios y publicación | 06–07 | arex_agent.mdm_domains, arex_agent.mdm_runs, arex_agent.mdm_candidates, arex_agent.mdm_golden_records, arex_agent.mdm_golden_members, arex_agent.mdm_relations, arex_agent.mdm_dictionary_entries, arex_agent.mdm_audit, arex_agent.mdm_publications | Registrada, nombres presentes | NV |
| 10 | `20261220000200_mdm_execution_lifecycle.sql` | Fase 6, ciclo y huellas | 09 | arex_agent.mdm_record_fingerprints | Registrada, nombres presentes | NV |
| 11 | `20261221000100_model_registry.sql` | 7.1, versiones y artefactos | 06–07, 09 funcional | arex_agent.published_models, arex_agent.published_model_versions, arex_agent.published_model_artifacts, arex_agent.published_model_sources, arex_agent.cleanup_unreferenced_model_artifact | Registrada, nombres presentes | NV |
| 12 | `20261221000200_dashboard_saved_definitions.sql` | 7.2, dashboards | 06, 11 | arex_agent.dashboard_saved_definitions | Registrada, nombres presentes | NV |
| 13 | `20261221000300_procurement_plans.sql` | 7.3, planes | 06, 11 | arex_agent.procurement_plans | Registrada, nombres presentes | NV |
| 14 | `20261221000400_predictive_runs.sql` | 7.4, predicción | 06, 11 | arex_agent.predictive_runs | Registrada, nombres presentes | NV |
| 15 | `20261222000100_user_privacy_acceptances.sql` | Aceptación por usuario | Auth, API privacidad | public.user_privacy_acceptances, public.accept_arex_privacy | Registrada, nombres presentes | NV |
| 16 | `20261222000200_arex_privacy_data_api.sql` | Control previo Data API | 15, PostgREST, authenticator | arex_privacy.require_acceptance | Registrada, nombres presentes | NV |

### Esquema de referencia observado en desarrollo

Consulta de solo lectura a pg_tables, information_schema.columns, pg_indexes, pg_policies y pg_proc. Nombres de columnas, índices y políticas observados para comparar con otro entorno. Se incluyen índices de restricciones. Se contrastaron los nombres declarados de tablas, funciones e índices explícitos del SQL con el catálogo. El catálogo local no es por sí mismo una especificación de producción. No se compararon byte a byte las migraciones históricas, todos los tipos, definiciones de funciones ni cada expresión de política. No se infiere equivalencia de permisos por el recuento.

| Tabla | Columnas de referencia | Índices | RLS y políticas por operación |
|---|---|---|---|
| arex_agent.capabilities | scope, options, revision, changed_by, changed_at | capabilities_pkey | true · capabilities_manage (ALL), capabilities_read (SELECT) |
| arex_agent.commits | scope, actor, target, version, operation_id, applied_at | commits_pkey, commits_scope_actor_operation_id_key | true · own_commits (ALL) |
| arex_agent.consolidation_projects | id, scope, owner_id, company_id, metadata, revision, created_at, updated_at | consolidation_projects_owner_idx, consolidation_projects_pkey | true · consolidation_projects_manage (ALL), consolidation_projects_read (SELECT) |
| arex_agent.consolidation_relationships | relationship_id, project_id, scope, owner_id, definition, created_at | consolidation_relationships_pkey, consolidation_relationships_project_idx | true · consolidation_relationships_manage (ALL), consolidation_relationships_read (SELECT) |
| arex_agent.consolidation_sources | source_id, project_id, scope, owner_id, metadata, artifact, created_at | consolidation_sources_pkey, consolidation_sources_project_id_source_id_key, consolidation_sources_project_idx | true · consolidation_sources_manage (ALL), consolidation_sources_read (SELECT) |
| arex_agent.dashboard_saved_definitions | dashboard_id, scope, owner_id, company_id, model_id, model_owner_id, model_version, snapshot_sha256, name, definition, revision, created_at, updated_at | dashboard_saved_definitions_pkey, dashboard_saved_model_version_idx, dashboard_saved_scope_updated_idx | true · dashboard_saved_delete (DELETE), dashboard_saved_insert (INSERT), dashboard_saved_read (SELECT), dashboard_saved_update (UPDATE) |
| arex_agent.events | id, scope, actor, recorded_at, event | events_pkey, events_recent | true · own_events (ALL) |
| arex_agent.mdm_audit | audit_id, project_id, domain_id, scope, owner_id, actor_id, action, subject_id, details, created_at | mdm_audit_pkey, mdm_audit_project_idx | true · mdm_audit_manage (INSERT), mdm_audit_read (SELECT) |
| arex_agent.mdm_candidates | project_id, domain_id, run_id, candidate_id, scope, owner_id, left_source_id, left_record_key, right_source_id, right_record_key, score, status, payload, decision, created_at, updated_at | mdm_candidates_pkey, mdm_candidates_project_id_run_id_left_source_id_left_record_key, mdm_candidates_review_idx | true · mdm_candidates_manage (ALL), mdm_candidates_read (SELECT) |
| arex_agent.mdm_dictionary_entries | project_id, domain_id, entry_id, scope, owner_id, attribute_id, original_value, normalized_value, equivalence_type, evidence, status, revision, created_by, updated_by, created_at, updated_at | mdm_dictionary_entries_pkey, mdm_dictionary_entries_project_id_domain_id_attribute_id_or_key, mdm_dictionary_normalized_idx | true · mdm_dictionary_entries_manage (ALL), mdm_dictionary_entries_read (SELECT) |
| arex_agent.mdm_domains | project_id, domain_id, scope, owner_id, definition, revision, created_at, updated_at | mdm_domains_pkey | true · mdm_domains_manage (ALL), mdm_domains_read (SELECT) |
| arex_agent.mdm_golden_members | project_id, domain_id, master_id, scope, owner_id, source_id, record_key, source_fingerprint, record_data, normalized_data, created_at | mdm_golden_members_master_idx, mdm_golden_members_pkey | true · mdm_golden_members_manage (ALL), mdm_golden_members_read (SELECT) |
| arex_agent.mdm_golden_records | project_id, domain_id, master_id, scope, owner_id, attributes, overrides, conflicts, status, revision, created_at, updated_at | mdm_golden_domain_updated_idx, mdm_golden_records_pkey, mdm_golden_records_project_id_domain_id_master_id_key | true · mdm_golden_records_manage (ALL), mdm_golden_records_read (SELECT) |
| arex_agent.mdm_publications | project_id, domain_id, scope, owner_id, source_id, domain_revision, master_count, semantic_sha256, is_current, revision, updated_at | mdm_publications_pkey | true · mdm_publications_manage (ALL), mdm_publications_read (SELECT) |
| arex_agent.mdm_record_fingerprints | project_id, domain_id, source_id, record_key, record_fingerprint, source_revision, last_run_id, scope, owner_id, updated_at | mdm_record_fingerprints_pkey, mdm_record_fingerprints_run_idx | true · mdm_record_fingerprints_manage (ALL), mdm_record_fingerprints_read (SELECT) |
| arex_agent.mdm_relations | project_id, domain_id, relation_id, scope, owner_id, relation_type, directed, left_source_id, left_record_key, right_source_id, right_record_key, conditions, evidence, status, created_by, created_at | mdm_relations_lookup_idx, mdm_relations_pkey | true · mdm_relations_manage (ALL), mdm_relations_read (SELECT) |
| arex_agent.mdm_runs | project_id, domain_id, run_id, scope, owner_id, domain_revision, algorithm_version, source_fingerprints, metrics, status, created_by, created_at, stage, progress, processed_count, total_count, execution_state, error, cancel_reason, started_at, finished_at, heartbeat_at, worker_instance | mdm_runs_domain_created_idx, mdm_runs_one_active_per_domain_idx, mdm_runs_pkey, mdm_runs_project_id_domain_id_run_id_key, mdm_runs_recovery_idx | true · mdm_runs_manage (ALL), mdm_runs_read (SELECT) |
| arex_agent.predictive_runs | run_id, scope, owner_id, model_id, model_owner_id, model_version, snapshot_sha256, created_at, status, payload | predictive_runs_pkey, predictive_scope_time | true · predictive_insert (INSERT), predictive_select (SELECT) |
| arex_agent.procurement_plans | plan_id, owner_id, scope, model_id, model_owner_id, model_version, snapshot_sha256, result_id, revision, created_at, metadata, records | procurement_plans_lookup, procurement_plans_pkey, procurement_plans_scope_owner_id_result_id_revision_key | true · plan_read (SELECT), plan_write (INSERT) |
| arex_agent.published_model_artifacts | scope, artifact_sha256, created_by, artifact, artifact_metadata, created_at | published_model_artifacts_pkey | true · published_model_artifacts_insert (INSERT), published_model_artifacts_read (SELECT) |
| arex_agent.published_model_sources | model_id, version, scope, owner_id, source_id, artifact_sha256, source_metadata | published_model_sources_lookup_idx, published_model_sources_pkey | true · published_model_sources_insert (INSERT), published_model_sources_read (SELECT) |
| arex_agent.published_model_versions | model_id, version, scope, owner_id, source_project_id, source_revision, snapshot, validation, snapshot_sha256, published_by, published_at | published_model_versions_history_idx, published_model_versions_model_id_version_scope_owner_id_key, published_model_versions_pkey | true · published_model_versions_insert (INSERT), published_model_versions_read (SELECT) |
| arex_agent.published_models | model_id, scope, owner_id, company_id, source_project_id, name, description, category, status, current_version, source_revision, validation, revision, created_by, created_at, updated_at, archived_at | published_models_model_id_scope_owner_id_key, published_models_pkey, published_models_project_idx, published_models_scope_status_updated_idx | true · published_models_insert (INSERT), published_models_read (SELECT), published_models_update (UPDATE) |
| public.empresa_usuarios | empresa_id, usuario_id, rol_id, activo, creado_por, created_at, updated_at | empresa_usuarios_empresa_rol_idx, empresa_usuarios_pkey, empresa_usuarios_usuario_activo_idx | true · empresa_usuarios_member_read (SELECT) |
| public.empresas | id, nombre, pais, nombre_comercial, nombre_normalizado, pais_normalizado, creada_por, created_at, updated_at | empresas_nombre_pais_unico, empresas_pkey | true · empresas_admin_update (UPDATE), empresas_member_read (SELECT) |
| public.perfiles | usuario_id, nombre_completo, email, rol_global_id, created_at, updated_at | perfiles_pkey | true · perfiles_member_read (SELECT) |
| public.preferencias_apariencia | usuario_id, font_family, base_size_px, updated_at | preferencias_apariencia_pkey | true · preferencias_apariencia_owner_all (ALL) |
| public.preferencias_usuario | usuario_id, empresa_id, preferencias, updated_at | preferencias_usuario_pkey | true · preferencias_owner_company_all (ALL) |
| public.roles | id, codigo, nombre, alcance, created_at | roles_codigo_key, roles_pkey | true · roles_authenticated_read (SELECT) |
| public.suscripciones | id, empresa_id, plan_codigo, estado, inicia_en, termina_en, proveedor_externo, referencia_externa, created_at, updated_at | suscripciones_empresa_id_key, suscripciones_pkey | true · suscripciones_member_read (SELECT) |
| public.user_privacy_acceptances | id, user_id, policy_version, accepted_at | user_privacy_acceptances_pkey, user_privacy_acceptances_user_id_policy_version_key | true · privacy_read_self (SELECT), privacy_record_self (INSERT) |

### Compatibilidad y controles pendientes

1. Antes de cualquier cambio futuro, obtener inventario autorizado de solo lectura del destino previsto y cotejar versiones, definiciones y permisos con la matriz. No ejecutar DDL en producción. Si el destino registra una versión y difiere la definición, tratarlo como divergencia de esquema, sin repetir scripts a ciegas.
2. Verificar que los clientes de Auth, Data API y SQL apuntan al mismo proyecto, sesión vigente y recibo de privacidad, membresía activa y rol autorizado. Validar login sin superusuario, sin BYPASSRLS, pertenencia al runtime, permisos de esquema y tablas, funciones de ámbito y política de escritura. Confirmar que otro actor de la misma empresa y un lector quedan limitados conforme al contrato. Evitar imprimir URL completas, contraseñas y JWT.
3. La migración 16, líneas 7-37, comprueba un db_pre_request anterior y configura el control de privacidad para PostgREST. Si existe otro hook hay que revisar su composición antes de promover. Verificar también el bloqueo de usuarios en Auth, la vía directa del runtime y la vía Data API. El proyecto local contiene archivos no versionados de privacidad y cambios previos en main.py y security.py. Las dos últimas migraciones están registradas aquí, pero el HEAD por sí solo no las reproduce.
4. `infra/proxy.js:4-45` reenvía configuración y restringe el número de réplicas a 1–16, con DSN obligatorio si hay más de una. La afinidad no valida el token ni equivale a almacenamiento compartido. Revisar en preproducción el presupuesto de conexiones por proceso, afinidad, renovación de sesión y pérdida de trabajos o conversaciones al rotar réplicas. Sin despliegue, prueba de tráfico ni cambio de secretos.
5. `git ls-files` mostró 166 archivos bajo perfiles de prueba de Chromium en `frontend/native/tests/.smoke-chrome-profile*`. El montaje de archivos estáticos de frontend/native justifica revisar la exclusión de perfiles, cachés y almacenamiento local del paquete de entrega. **Riesgo preventivo P1**. No se leyeron credenciales de esos perfiles ni se comprobó exposición pública. No se borraron archivos. Confirmar con revisión de artefactos autorizada antes de distribuir.

## 10. Plan priorizado de corrección y aceptación

Las acciones siguientes son propuestas. **No se ha aplicado ninguna corrección.**

| Orden | Prioridad y responsable sugerido | Trabajo | Criterio verificable para cerrar |
|---|---|---|---|
| 1 | P0 · Persistencia y QA | D. Definir equivalencia de escalares temporales por tipo y precisión, compatibilidad de lectura de snapshots previos y diagnóstico por fuente/columna sin valores sensibles. | Los cuatro XLSX originales sin convertir se guardan, se recuperan tras reinicio y reautenticación y conservan las ocho fuentes, claves, fechas tipadas, importes, modelo y relación. Repetir con derivada y comprobar nueve fuentes. Una pérdida real sigue fallando y revierte cambios. |
| 2 | P1 · Backend y operación | A. Correlacionar solicitudes, separar errores de Auth, permisos, SQLSTATE y pool, registrar etapa y duración de manera sanitizada. | Reproducir en laboratorio desconexión, objeto ausente, rol insuficiente, conflicto y timeout. Cada caso es distinguible en registros sin filtrar secretos. Identificar la petición histórica o documentar que quedó sin evidencia. |
| 3 | P1 · Seguridad y plataforma | H. Conciliar versiones de privacidad, despliegue reproducible, hook y aislamiento. Revisar paquete estático y excluir artefactos de pruebas en la preparación futura. | Instalación limpia aislada con las 16 versiones y contrato correcto. Cero perfiles del navegador en el paquete. Matriz de dos usuarios y dos empresas con lectura, escritura, bloqueo, sesión vencida y cambio de empresa. |
| 4 | P1 · Relaciones y frontend | E y B. Separar configuración del usuario de las métricas recalculadas. Representar ausencia de puntuación y cero genuino por separado. | PATCH, validate, confirm, redetectar y reabrir conservan dirección permitida, claves e identidad. Casos automáticos, manuales y compuestos. Cero válido sigue mostrando 0 %, no evaluado muestra texto explícito. |
| 5 | P1 · BI | F. Especificar denominador, jerarquía, período y política de filtros para cada indicador. | Conciliación independiente por SKU, familia y selección, con total general, filtrado y padre. Pruebas de total cero, devoluciones y subtotal no aditivo. Sin ampliación del ámbito de empresa. |
| 6 | P1 · Producto y QA | G. Decidir alcance de Resultados y exportaciones tras autorización. | Descargar resultado completo y resultado filtrado, no solo la página visible. Reabrir y comparar identificadores, fechas, 288 filas de detalle cuando proceda y los seis agregados. Probar permisos y texto que una hoja de cálculo pudiera interpretar como fórmula. |
| 7 | P2 · Calidad y datos | C. Etiquetar lado muchos, incumplimiento de unicidad, duplicados de fila y huérfanos por separado. | 282 repeticiones de FK informativas y cero filas repetidas. Una dimensión alterada con duplicados bloquea el cálculo inseguro. La selección de umbral de cobertura queda documentada. |
| 8 | P2 · Rendimiento y operaciones | I. Medir memoria, coste de reserialización, conflictos, límites por compañía, caducidad, LRU y concurrencia. | Medición reproducible de p50/p95 y máximos con proyectos pequeños y cercanos a cuota, apertura fría, rotación de instancia y dos editores, sin publicar resultados parciales. |
| 9 | P2 · Integración y QA | J. Decidir qué rutas I necesitan controles. Completar pruebas de 05/06, MDM, histórico, Dashboard, compras y predicción. | Flujo de datos maestros con conflicto, publicación, consumo por fase, versión obsoleta, reintento y aislamiento. Verificar planes y stock sin sumar snapshots de períodos distintos. |
| 10 | P2 · IA y privacidad | J. Evaluar solicitudes naturales, permisos revocados, voz, cancelación y trazabilidad en entorno autorizado para cada proveedor. | Registro de selección correcta, valores comprobables, abstención justificada y coste. Separar errores de resolución, consulta y generación. Las propuestas requieren confirmación y revisión vigentes. |
| 11 | P3 · UX y mantenimiento | K. Revisar mensajes del Modelador y compatibilidad futura de TestClient. | Texto coherente con el planificador. Suite sin aviso tras revisar compatibilidad, sin introducir dependencias por defecto. |

### Oráculo mínimo reproducible

Este cálculo externo usa exclusivamente los libros 01 y 06 en lectura. El control no se añade al proyecto. Los códigos son de seis posiciones en este conjunto específico.

```python
from pathlib import Path
import pandas as pd

base = Path("../../Pureba Consolidado")
ventas = pd.read_excel(next(base.rglob("01_Ventas.xlsx")), sheet_name="Ventas",
                       dtype={"Articulo_ID": str})
ventas["Articulo_ID"] = ventas["Articulo_ID"].str.zfill(6)
assert len(ventas) == 288 and ventas.duplicated().sum() == 0
assert ventas.Articulo_ID.duplicated().sum() == 282
por_sku = ventas.groupby("Articulo_ID").Venta_Neta_RD.sum()
assert len(por_sku) == 6 and por_sku.sum() == 8227200
assert por_sku.sum() - ventas.Costo_Venta_RD.sum() == 3036480
porcentaje = 100 * por_sku / por_sku.sum()
anual = ventas[ventas.Fecha.dt.year == 2025].groupby("Articulo_ID").Venta_Neta_RD.sum()
control = pd.read_excel(next(base.rglob("06_Control_Validacion_NO_CARGAR.xlsx")),
                        sheet_name="Por_Articulo_2025", dtype={"Articulo_ID": str})
control["Articulo_ID"] = control["Articulo_ID"].str.zfill(6)
assert anual.to_dict() == control.set_index("Articulo_ID").Venta_Neta_RD.to_dict()
```

### Cierre de la etapa

El bloqueo de fechas, los ceros manuales, el aviso de repeticiones y el cambio de dirección son reproducibles. Las sumas de ventas se conciliaron sin multiplicación en el escenario ensayado. El fallo histórico de Supabase, la paridad de producción, la exportación nativa y la interpretación libre por proveedores reales siguen abiertos por motivos distintos. Las comprobaciones locales no acreditan una fase completa ni autorizan un despliegue. Se entrega el diagnóstico para decidir el alcance de las correcciones.
