# AREX IA y la automatización de Consolidación de Datos

**Auditoría técnica y funcional · Diseño para revisión · 23 de diciembre de 2026**

[Anexo A · 184 operaciones HTTP y 47 herramientas](AREX_INVENTARIO_API_HERRAMIENTAS_IA.md) · [Anexo B · Contratos de indicadores](AREX_CATALOGO_KPI_AUTOMATIZACION.md) · [Anexo C · Pruebas reproducibles](AREX_EVIDENCIA_AUTOMATIZACION_IA.md)

## 1. Dictamen y decisión solicitada

**Sí, es viable con la infraestructura existente. Hoy no existe una ejecución autónoma de extremo a extremo.** La vía más corta es conectar el asistente actual a un proyecto con revisión fija, delegar en los servicios de Consolidación y entregar al constructor de Dashboard una definición validada sobre una publicación exacta. Hay dos activos especialmente valiosos. El motor calcula y puede justificar resultados. Dashboard ya interpreta configuraciones de varias visualizaciones. Ninguno requiere generar código ejecutable con un modelo de lenguaje.

La primera entrega que recomiendo autorizar es una **previsualización asistida de ventas por familia**. Debe producir el plan, explicar las claves y mostrar el total conciliado sin modificar el proyecto. A continuación se puede habilitar el guardado de un Dashboard nuevo con aprobación explícita. Posponer la autonomía de escritura hasta superar las pruebas de aislamiento, reinicio, idempotencia y exactitud. La etapa D de seguridad y privacidad permanece pendiente de autorización independiente.

### Qué cambia la decisión

- **Hecho reproducido.** Una conversación con sección de Consolidación sin otro contexto habilitó solo `navegar`. Al elegir publicación habilitó cuatro herramientas, tres de negocio y navegación. El registro completo no equivale a permisos de un turno.
- **Hecho reproducido.** El flujo del asistente aceptó texto con una cifra sin cálculo al simular al proveedor. El mismo sistema, cuando usa el motor, recupera ventas de 1.000, beneficio bruto de 130 y margen de 13 % en el caso sintético. Las cifras mostradas y verbalizadas deben salir de resultados trazables.
- **Hecho reproducido.** Una clave N:1 con un huérfano entre cuatro filas pasó la validación estructural con advertencia. Una relación 1:1 unidireccional admite recorridos en ambos sentidos en el planificador. La automatización necesita criterios más estrictos.
- **Hecho de código.** La interrupción de una ejecución de transformación puede quedar registrada como fallo por reinicio. El plan conversacional y sus límites viven en un proceso. Una solicitud abierta no garantiza continuidad.
- **Hipótesis por medir.** El PostgreSQL ya utilizado por AREX puede coordinar una primera cola de baja concurrencia. Falta demostrar su capacidad con el tamaño de contenedor, tráfico, cuotas de proveedor y plan Cloudflare contratados. No hay evidencia para dimensionar un servicio nuevo ahora.

### Alcance y fuerza de la evidencia

Se revisó el árbol local de `analizador_compra`, incluidos cambios locales, con referencia Git `8ccf950`. Las rutas son relativas a este directorio. Se cruzaron declaraciones, funciones, contratos, pantallas, pruebas y antecedentes de las fases 1–7.5. **E** indica ejecución local en esta auditoría, **C** lectura de código, **H** evidencia histórica sin repetir y **P** diseño propuesto. Una referencia C prueba la existencia del camino, sin certificar datos, permisos o disponibilidad desplegada. No se consultaron producción, proveedores reales ni Supabase. No se ejecutaron migraciones, despliegues ni cambios funcionales. La versión instalada en producción puede diferir.

**E** · 485 pruebas Python aprobadas, 3 omitidas y 7 advertencias. 54 pruebas Node aprobadas. Las tres omitidas requieren PostgreSQL y usuarios autorizados. Las pruebas con proveedor, publicación o autenticación simulados validan el cableado local. Se detallan más adelante sus límites. No se certifica una fase por el conteo.

### Guía de lectura

Para decidir alcance, revisar primero el dictamen, los riesgos del apartado 12 y las fases del 14. Los apartados 2 a 6 contienen el diagnóstico del recorrido actual. Los apartados 7 a 11 describen la solución propuesta y sus restricciones. El apartado 13 define cómo demostrar que funciona.

## 2. Arquitectura actual y matriz de reutilización

Las pantallas HTML/CSS y módulos JavaScript llaman a FastAPI. El backend autentica, resuelve empresa y ejecuta servicios sobre DataFrames. Los proyectos temporales y las sesiones de datos tienen ciclos distintos. Los proyectos guardados usan PostgreSQL y sus instantáneas. El registro de modelos publica versiones. Dashboard y la parte empresarial de AREX IA consumen esas versiones. El proyecto editable, la sesión de datos, el resultado de Proyectado y la publicación son cuatro referencias distintas.

**Clasificación** · R = Existente y reutilizable · M = Existente, pero requiere mejoras · P = Parcialmente implementado · N = No implementado · B = Bloqueado por dependencias o riesgos. La clase corresponde al alcance indicado en cada fila. En las tablas de código, S representa `backend/services/`, Cn representa `S/consolidation/`, A representa `S/arex_agent/` y J representa `frontend/native/js/modules/`. Las rutas HTTP parten de `/api/v1`. La letra Q abrevia `/consolidation/projects/{project_id}`. El anexo A da todos los métodos y sus manejadores.

| Capacidad actual y evidencia | Código y pantalla | API o herramienta | Clase | Dependencia, límite y uso recomendado |
|---|---|---|---|---|
| Sesión, identidad y aceptación C | backend/security.py:23,88 · S/privacy.py · J/companies.js | /companies/context, /privacy/status | M | JWT verificado en Supabase y recibo requerido. Reautorizar al reanudar |
| Proyectos y originales C/H | Cn/projects.py:175,257,286,605 · storage.py:108,277,433 · J/consolidation.js:603 | Q, Q/save, Q/sources | R | Separar temporal de persistente. Fijar revisión antes del trabajo largo |
| Inspección y carga C | Cn/ingestion.py:36,80,113,133,154,190 · J/consolidation.js | Q/sources/inspect, Q/sources, Q/sources/from-dataset | R | CSV, XLSX, XLSM, hojas y encabezados elegidos. Validar la selección antes de inferir |
| Perfil estadístico y semántico C | Cn/profiling.py:15,60,147 | Q/profile, Q/sources/{source_id}/profile | M | Tipos, patrones y calidad. Falta un contrato del grano empresarial |
| Relaciones C/E | Cn/relationships.py:210,346,435,462 · J/consolidation.js:1443 | Q/relationships y detect, validate, decision | M | Detección simple, validación compuesta. Añadir reglas de cobertura y dirección |
| Modelador editable C | Cn/modeler.py:16,93 · projects.py:454 · J/consolidation-modeler.js:31,228,320,648,703 | Q/model, Q/model/validate | R | Diagrama, historial local y diagnósticos. Generación por IA pendiente |
| Transformaciones y calidad C | Cn/transforms.py:227,368,597,688,807 · J/consolidation-transformations.js | Q/joins/diagnose, Q/pipelines, Q/quality/run | R | Lista cerrada, dependencias y vista previa. Requiere política por operación |
| Ejecuciones parciales C | Cn/executions.py:52,119,255,280 · projects.py:1319 | Q/executions/{execution_id}, cancel | P | Seguimiento y cancelación locales. Falta reanudación distribuida |
| Datos maestros C | Cn/mdm_jobs.py:18 · projects.py:330 · backend/api/routes/consolidation.py:1406,1631 · J/consolidation-mdm.js | Q/mdm/domains y publicación | M | Reutilizar diccionarios y candidatos. No fusionar identidades por parecido |
| Semántica y medidas C | Cn/analytics/catalog.py:41 · expressions.py:21 · J/consolidation-analytics.js | Q/analytics/catalog | R | Tablas, dimensiones, jerarquías, dependencias y unidades. Aprobación de conceptos |
| Indicadores C/E | Cn/analytics/indicators.py:52–116,146,181 | Q/analytics/indicators y preview | M | 57 plantillas. Un alias coincidente no garantiza datos aptos |
| Consultas, tiempos y totales C/E | Cn/analytics/engine.py:127,709,942,1098,1494,1541,1960 · temporal.py:39,81,171 | Q/analytics/query, validate, saved-queries, drill-through | R | Aislar hechos y fijar período, denominador y revisión. Probar cada caso |
| Exportaciones C/H | backend/api/routes/consolidation.py:1183 y anexo A · Cn/exports.py | Q/analytics/export, Q/sources/{source_id}/export | R | Excel de consultas o fuentes. Falta exportación integral del tablero generado |
| Registro semántico publicado C | S/model_registry.py:185,272,397–469,538,641,718,746 · J/consolidation-model-registry.js | /consolidation/models | R | Borrador, validación, versión y archivo. Conservar huella exacta |
| Dashboard dinámico C/E | S/dashboard_intelligence.py:24,189,245–354 · J/dashboard-intelligence.js:179,454,926,954 | /dashboard/models, /dashboard/saved | M | Constructor y guardado reales. Faltan publicación por agente y actualización gobernada |
| Pronósticos y compras C | S/predictive_registry.py:13,42 · procurement_plans.py:47,90 · J/predictive.js, procurement.js | /dashboard/forecast, /projected · recursos_publicados | M | Contexto, historial y parámetros propios. Consultar un plan guardado difiere de generarlo |
| Asistente actual C/E | S/arex.py:129–292 · A/registry.py:113–226 · J/arex-chat.js:674–684 | /arex/chat/stream | M | Mantener registro, transporte, eventos y conversación. Añadir ámbito de proyecto |
| Voz y propuestas C | backend/api/routes/arex.py:245 · A/proposals.py:341,382 · J/arex-chat.js:957,1249 | /arex/voice/transcribe, /arex/actions/{proposal_id}/apply | M | Validar intención y vincular confirmación al plan resultante |
| Proyecto activo en IA, botón, diseño y publicación autónomos C/E | J/consolidation.js:603,736 frente a J/arex-chat.js:680 y A/context.py:29 | Sin contrato de tarea de proyecto | N | Conectar al registro actual, no duplicar el asistente |
| Trabajo duradero y autorización delegada C | A/orchestrator.py:30 · infra/worker.js:6,16,101–113 | Sin API de ejecución integral | B | Pérdida de contexto y restricciones de autorización pendientes de resolver |
| Prueba integral de producción | backend/tests/test_consolidation_postgres_integration.py:47,290,665 | Fuera de alcance | B | Validar en entorno desechable autorizado antes de cualquier habilitación |

### Trazabilidad por fase y superficie web

La base de fuentes y almacenamiento está descrita en [PostgreSQL](AREX_CONSOLIDACION_POSTGRESQL.md). Las fases [2](AREX_CONSOLIDACION_FASE2.md), [3](AREX_CONSOLIDACION_FASE3_MODELO_VISUAL.md), [4](AREX_CONSOLIDACION_FASE4_TRANSFORMACIONES_CALIDAD.md), [5](AREX_CONSOLIDACION_FASE5_MOTOR_ANALITICO.md) y [6](AREX_CONSOLIDACION_FASE6_MASTER_DATA_MANAGEMENT.md) aportan respectivamente relaciones, modelado, preparación, análisis y datos maestros. Sus operaciones tienen servicios y pantallas separados. El módulo de datos maestros es opcional si las claves están resueltas.

[7.1](AREX_CONSOLIDACION_FASE7_1_MODEL_REGISTRY.md) y [7.2](AREX_CONSOLIDACION_FASE7_2_DASHBOARD_INTELLIGENCE.md) son las dependencias inmediatas para materializar una versión y consumirla en Dashboard. [7.3](AREX_CONSOLIDACION_FASE7_3_PROCUREMENT_INTELLIGENCE.md) y [7.4](AREX_CONSOLIDACION_FASE7_4_PREDICTIVE_INTELLIGENCE.md) especializan compras y predicción. [7.5](AREX_CONSOLIDACION_FASE7_5_AI_INTELLIGENCE.md) aporta consulta empresarial e interacción. Su cobertura es parcial para el nuevo objetivo. Permite usar una publicación, pero quedan fuera del flujo del agente la selección del proyecto editable, el procesamiento completo de fuentes, la autoría del modelo y la publicación vinculada del tablero. Las fases F0–F7 del apartado 14 corresponden a la propuesta futura.

**C.** frontend/native/index.html:12–40 carga estilos por módulo y el punto de entrada js/core/app.js. El lienzo y las tarjetas tienen estilos propios en frontend/native/css/modules/consolidation.css:153–163 y dashboard.css:350 en adelante. J/dashboard.js:944–946 monta el constructor y :1066–1069 comprueba la empresa al abrir un guardado desde navegación. Conservar estos componentes y verificar en navegador teclado, foco, lectores de pantalla, temas y vista estrecha. El nuevo botón del apartado 8 es un diseño textual.

**C/E.** Durante la auditoría se observaron cambios locales ajenos a esta entrega en J/arex-chat.js y frontend/native/css/modules/arex.css. Se conservaron. En la segunda lectura, arex-chat.js:183,742–746,1313–1315 y arex.css:14–16 muestran un indicador de conexión a partir de configuración o del resultado del envío. La presencia de configuración no prueba disponibilidad del proveedor en ese instante. La nueva vista no identifica por mensaje el proveedor efectivo o el respaldo. Antes de autorizar datos externos debe identificarse el destino. Las referencias del chat se ajustaron a esa lectura.

## 3. Qué puede hacer hoy el asistente

**C/E.** El inventario contiene 29 lecturas, 10 escrituras, 5 herramientas de navegación, 2 de cálculo y 1 de sugerencia. El procedimiento `enabled` de S/arex.py:155–178 limita la oferta y `dispatch` vuelve a validar la llamada. Una etiqueta de herramienta no concede acceso a un proyecto. `consultar_fuentes` se refiere a Integración y `consultar_relaciones` a otro contexto de conexión. No se deben reutilizar sus identificadores como si fueran de Consolidación.

| Función solicitada | Clase y evidencia actual | Decisión |
|---|---|---|
| Identificar proyecto y fuentes, inspeccionar columnas | N para proyecto. M para sesión y publicación. J/arex-chat.js:279–325,680 · A/integration.py:12–59 | Pasar referencia explícita desde la pantalla y resolverla de nuevo en servidor |
| Comprender un objetivo, pedir precisiones | P. Texto libre y llamadas elegidas por el proveedor. Sin evaluación de comprensión comercial en vivo | Registrar campos faltantes y respuestas tipadas, con alternativas respaldadas por columnas reales |
| Planificar, gestionar dependencias y ejecutar varios pasos | P. A/orchestrator.py:30–70 secuencia herramientas. Existe orden topológico ETL separado | Compilar un plan comprobable y acotado antes de iniciar acciones |
| Detectar errores, corregir, recuperar | P. Validación, errores y respaldo de proveedor. No hay reparación verificable de una tarea completa | Solo reintentar fallos transitorios. Pedir decisión ante ambigüedad |
| Solicitar aprobación, deshacer | M. A/proposals.py y /arex/data/undo, /arex/projected/undo para módulos existentes | Crear autorización por operación y versión. No inferir reversibilidad de otros módulos |
| Mantener contexto y mostrar avances | P. A/business.py:14–48 y eventos de backend/api/routes/arex.py:93–243 | Persistir etapa, evidencias y secuencia de eventos por ejecución |
| Cancelar | P. Existe cancelación de conversación y ejecución ETL. Interrumpir audio o HTTP no revierte publicaciones | Cancelación cooperativa por tarea y por etapa |
| Consultar y explicar resultados | M. A/intelligence.py:44–138 sobre publicación elegida. Resultados y tarjetas, explicación generativa | Anclar cada cifra, limitar explicaciones a hechos demostrables |
| Navegar a Dashboard y abrir uno guardado | R. J/arex-chat.js:353–357,722 y test_ai75.py:172 | Reutilizar apertura con identidad de publicación y revisión del tablero |
| Crear, actualizar o publicar desde IA | N en contexto publicado | Añadir acción controlada con validación de resultados y visibilidad |

**Límites.** El turno tiene hasta 13 iteraciones del proveedor, 12 pasos, 5 llamadas de negocio y presupuesto de 120 s comprobado entre operaciones. S/arex.py:184–245 recorta a ocho mensajes en la construcción de contenido de Gemini. El control de 64.000 tokens depende del consumo declarado y de que haya llamadas posteriores. Si el proveedor omite consumo no hay una cota equivalente por esa vía. A/business.py vincula conversaciones en memoria con capacidad acotada. A/orchestrator.py recorta contenido. Ni el historial ni un extracto permiten reconstruir los datos procesados tras un reinicio.

## 4. De los archivos al modelo

### 4.1 Identificar fuentes sin inventar significado

**C.** La inspección ya enumera archivos y hojas. La lectura usa la fila elegida y tipos de objeto. `_preserve_zero_padded_cells` trata formatos de ceros a la izquierda. El perfil utiliza nombres normalizados, patrones y estadísticas. Ninguna de estas señales demuestra por sí sola que «total» sea ingreso neto o que dos códigos iguales representen la misma entidad. Un cero inicial perdido antes de cargar el archivo no es reconstruible sin una regla conocida.

**P.** Empezar por inventariar exclusivamente las fuentes seleccionadas con ID, revisión, huella, origen o derivación, columnas visibles, tipos físicos, conteos, nulos, dominios y posibles claves. Comparar varias filas candidatas de encabezado por completitud, estabilidad y tipos de las filas siguientes. Consultar si hay empates, encabezados combinados o varias tablas por hoja. Aplicar las siguientes decisiones antes de pedir razonamiento semántico.

| Concepto | Evidencia calculable localmente | Cuándo detenerse |
|---|---|---|
| Fecha, período, calendario | Éxito de conversión, rango, frecuencia, vacíos, fechas de pedido y contabilización | Día/mes intercambiables, zonas o corte fiscal sin definir |
| Artículo, cliente, vendedor | Nombre, tipo textual, patrón de longitud, unicidad por empresa y cobertura contra maestro | Distintos catálogos, reutilización de códigos, claves históricas sin vigencia |
| Factura, transacción, línea | Clave única candidata por serie, sucursal, documento y línea. Comparar importe repetido de cabecera con suma de líneas | No distinguir cabecera de detalle o devolución de anulación |
| Cantidad, precio, costo, venta | Unidades, signo, moneda, reconciliación de cantidad por precio menos descuentos e impuestos según contrato | Costo unitario frente a costo extendido, mezcla de neto y bruto |
| Existencia y movimientos | Clave artículo, almacén y fecha. Saldo inicial más entradas menos salidas contra cierre | Instantánea frente a flujo, faltantes de fechas o saldos sin corte |
| Familia, marca, categoría, zona | Dependencia funcional por entidad y vigencia. Revisar cambios y jerarquías reales | Productos con varias categorías sin regla de reparto o territorios superpuestos |
| Moneda y unidad | Catálogo, origen, destino, paridad, fecha de vigencia, factor de empaque | Sin tasa o conversión autorizada, separar series y excluir agregados mixtos |
| Nulos, duplicados y atípicos | Distinguir clave repetida, fila idéntica, clave de negocio conflictiva, faltante y extremo estadístico | No suprimir filas solo por repetición o desviación |

El proveedor recibe identificadores opacos y estadísticas permitidas. Puede ordenar hipótesis existentes, señalar evidencia faltante y formular una pregunta. El backend verifica que cada referencia exista, que el tipo sea admisible y que el grano declarado explique las claves. Conservar para cada mapeo fuente, columna, rol, unidad, pruebas, excepciones, decisión y versión. Diferenciar dato desconocido, ausente y cero.

### 4.2 Relaciones y modelado

**C/E.** `detect_relationship_candidates` considera columnas individuales, con descubrimiento acotado a 5.000 valores de muestra, 400 columnas, 20.000 comparaciones y 250 candidatos. `validate_key_relationship` admite listas ordenadas de columnas, calcula sobre claves y no materializa un cruce. Detectar automáticamente combinaciones de varias columnas requiere una búsqueda adicional acotada, por ejemplo añadir sucursal a una factura repetida y validar la combinación completa. Una sugerencia puede persistir mediante `store_relationships` en backend/api/routes/consolidation.py:372. El modo de solo lectura debe usar el cálculo puro y mantener la propuesta fuera del proyecto.

- **Evidencia manual.** backend/api/routes/consolidation.py:199–225,431–454,557 y backend/schemas/consolidation.py:243–249 distinguen validación de claves y puntuación automática. El esquema oculta el patrón heredado de siete ceros únicamente en registros manuales. J/consolidation.js:1458–1463 muestra «no evaluada» cuando no hay componentes y convierte a porcentaje los números finitos. Conservar un cero calculado. El formato actual redondea a enteros y puede mostrar 0 % para un valor positivo pequeño. El plan debe usar el valor original y registrar si se evaluó cada componente.
- **Cobertura.** Cn/relationships.py:140–161 usa valores distintos y filas **no nulas** de origen como bases distintas. Mostrar además nulos y cobertura sobre todas las filas. Coincidencia, integridad, unicidad, semántica, encabezado, tipo y patrón son señales independientes. Las ponderaciones no son probabilidades.
- **Repeticiones.** En E2, 288 ventas de seis artículos son compatibles con 282 repeticiones de origen. La advertencia genérica de Cn/relationships.py:491–504 puede confundirlas con errores. Invertir la clave para 1:N puede marcar riesgo aunque sea una cardinalidad válida. El riesgo depende del hecho y del sentido de la combinación. Validar unicidad en el lado uno y comparar filas e importes antes y después.
- **Dirección.** Cn/modeler.py:39–48 orienta `single` del lado uno al muchos y en 1:1 de origen a destino. Cn/analytics/engine.py:68–124 descarta `none`, exige un camino único, excluye N:N y restringe `both` a 1:1, pero admite ambos recorridos de 1:1 con `single`. E3 lo confirma con filtro real. El camino de búsqueda desde el hecho es inverso a la propagación del filtro. Fijar una verdad común entre diagrama, persistencia y consulta. Dejar 1:1 en revisión hasta resolverlo.
- **Calidad.** `valid` en Cn/relationships.py:520–525 exige alguna coincidencia, cardinalidad compatible y ausencia de N:N. No exige correspondencia total. Los controles al confirmar y ejecutar son adicionales. Cn/analytics/engine.py:1703–1726 comprueba duplicados antes del cruce. `diagnose_join` y `_run_join` en Cn/transforms.py:227–354 estiman cardinalidad y bloquean N:N.

**P. Política inicial de aceptación.** Proponer sin activar. Permitir en una copia de trabajo solo N:1 o 1:N orientada correctamente, con validación completa, claves del lado uno únicas y no nulas, cobertura íntegra, mapeo semántico aprobado, única ruta, ninguna decisión pendiente y conservación de conteo y suma por moneda. Si hay competidores, confianza insuficiente, nulos, huérfanos, caminos ambiguos o costos sin asignación, mostrar las diferencias y pedir decisión. Una confirmación no vuelve seguro un cruce N:N. Exigir puente con pesos conciliados o preagregación a grano común y nuevo control. No establecer un umbral universal de confianza sin calibración.

**P. Modelo.** Construir un borrador separado. Preferir estrella con ventas por línea y dimensiones de artículo, cliente, vendedor y fecha. Usar copo de nieve solo si las relaciones de categoría o región son únicas y preservan historia. Compartir una dimensión entre ventas y existencias tras verificar equivalencias de entidad y período. Agregar cada hecho por separado y alinear al grano común. Marcar PK y FK como candidatas hasta verificarlas, sin DDL. Jerarquías explícitas como año fiscal → período → fecha o familia → artículo. `calendar_attributes` y ventanas temporales no demuestran que exista un generador autónomo de tabla calendario completa. Verificar huecos y años bisiestos. Separar coordenadas visuales de relaciones confirmadas y catálogo analítico. Reutilizar `arrangeModel`, diagnóstico y edición. Mostrar diferencias, guardar con revisión esperada y conservar el modelo previo.

### 4.3 Transformaciones, calidad y conservación

**C.** Cn/transforms.py:23–46 declara 22 operaciones. Incluye selección, orden, filtros, cambio de tipos, separación, concatenación, recorte, mayúsculas, minúsculas, sustituciones, nulos, eliminación de duplicados y filas vacías, redondeo, partes de fecha, cálculo, agrupación, anexado y combinación. Expresiones restringidas por árbol sintáctico. `validate_pipeline_graph` y `topological_pipeline_order` validan dependencias. `analyze_quality` ejecuta reglas. Cn/projects.py:997,1139,1174,1214,1319 conserva definiciones, reglas y estado y publica resultados del conjunto. Esa frontera no abarca guardar un Dashboard ni publicar un modelo.

**P.** Planificar sobre copias. Antes de ejecutar, calcular conteo, nulos, conversiones fallidas, colisiones de códigos, cardinalidad, sumas y filas afectadas. Comparar la vista previa con el resultado completo. Normalizar fechas solo con formato inequívoco y códigos solo con contrato de longitud. Eliminar, rellenar, enmascarar permanentemente, consolidar maestros o sustituir datos sensibles requiere aprobación explícita incluso en un derivado que se vaya a publicar. Ante duplicados contradictorios, crear informe de excepciones. Marcar anomalías por regla empresarial o distribución local, sin corregirlas automáticamente. Moneda y unidad exigen tabla de conversión vigente, trazabilidad y control de redondeo. No se comprobó un conversor universal ni un detector de anomalías aplicable a todo dominio.

**C/H.** Cn/storage.py:131–181,238,323–353 produce artefactos de DataFrame en Parquet o XLSX, conserva tipos y comprueba huella y lectura posterior. El XLSX generado escribe una hoja AREX_DATA. Esto preserva datos tabulares de origen bajo los límites permitidos. **No garantiza recuperar el libro binario original, sus macros, fórmulas, hojas omitidas ni formato.** El [ensayo previo de persistencia](AREX_CORRECCIONES_P0_P1_DESARROLLO.md) documenta importación, reapertura y exportación. Si se exige custodia del archivo exacto, establecer retención cifrada, permiso y huella binaria por separado antes de prometerla. Para reversión, conservar la entrada y receta inmutables, publicar una derivada nueva y poder volver a seleccionar la anterior. Reconstruir desde la fuente cuando una agregación haya perdido detalle.

## 5. Exactitud analítica y selección de indicadores

**C/E.** `validate_catalog` valida referencias, unidades y dependencias. `expressions.py:21` contempla SUM, AVG, MIN, MAX, COUNT, COUNT_ROWS, COUNT_DISTINCT y MEDIAN. Diferenciar filas de valores no nulos. Recalcular conteos distintos, promedios, tasas y márgenes al nivel del total. Los saldos usan semántica temporal y entidad. `_merge_fact_results` no sustituye la comprobación comercial del grano. `_add_shares` calcula sobre el universo pertinente antes de paginar. Conservar las dimensiones ordenadas.

| Selección | Significado y prueba |
|---|---|
| general | Recalcula sin filtros dimensionales ni navegación de detalle, conserva el contexto temporal explícito. Una fecha puesta solo como filtro puede quedar fuera del denominador. E2 devuelve 40 % y 50 % |
| filtered | Total de todas las filas filtradas, independiente de la página. E2 devuelve 44,444444 % y 55,555556 % |
| parent | Total recalculado por prefijo de dimensiones. En familia → día divide por la familia, no por la suma de porcentajes. Ver test_consolidation_analytics.py:1019 |
| Cero y ventanas | Denominador cero devuelve nulo en el caso probado. engine.py:134–143 rechaza participación con ventana móvil y ventana móvil con contexto temporal. No sustituir por otra métrica en silencio |

**P.** Instalar las definiciones empresariales sobre las 57 plantillas existentes y las medidas de cada proyecto. `list_indicators` sugiere por alias de medidas activas. `compile_indicator` prepara el indicador. La disponibilidad por texto es una hipótesis. Validar fórmula, tipo, grano, cobertura, moneda, calendario, versión y autorización. El [anexo B](AREX_CATALOGO_KPI_AUTOMATIZACION.md) precisa las entradas por indicador. Si faltan costos, mostrar ventas y bloquear margen. Sin historia completa no afirmar que un cliente es nuevo. Sin existencias ni demanda comparable no indicar riesgo de agotamiento. Pronosticar solo con frecuencia estable, suficientes ciclos, evaluación fuera de muestra y comparación con referencia simple o estacional. Publicar error, horizonte y escenarios. No presentar un pronóstico como pedido ejecutado.

**H.** La referencia previa registra ventas de 8.227.200 y 720.000 para 000101, equivalentes a aproximadamente 8,75146 % del total. Usarla como segundo patrón de aceptación de los Excel cuando se autorice la prueba completa. E2 emplea cifras sintéticas diferentes.

## 6. Dashboard dinámico y semántica de publicación

**C/E.** Hay que distinguir la vista de datos de sesión J/dashboard.js del constructor J/dashboard-intelligence.js. El segundo permite composición dinámica. backend/schemas/dashboard_intelligence.py:36–99 prohíbe campos extra, admite de 1 a 12 widgets, hasta 12 elementos de diseño y 20 filtros compartidos. `_validated_definition` combina filtros evitando repeticiones y construye planes. **Guardar una definición no comprueba por sí mismo las cifras**. `execute_published_query` ejecuta con la versión y huella indicadas. `consumable_model` permite published y stale y rechaza archived. La automatización debe advertir sobre una versión desactualizada y exigir decisión para usarla.

| Elemento | Clase | Comportamiento actual y ampliación mínima |
|---|---|---|
| Nombre y objetivo | M | Nombre existente. Guardar objetivo aprobado y trazabilidad en la tarea vinculada, sin campos libres extra en el contrato actual |
| Tarjetas, tablas y gráficos | R | J/dashboard-intelligence.js:4–8,454–536,605. KPI, tabla, matriz, barras horizontales, columnas, agrupadas, apiladas, líneas y área |
| Participación, ranking, comparación temporal | M | Usar consulta ordenada y limitada, total completo y comparación. Validar que la serie muestre la medida porcentual correcta. No se encontró tipo circular autorizado |
| Combinado, mapa de calor, alertas y relato persistente | N como tipos específicos del constructor revisado | Posponer hasta definir tipos, escalas, leyendas y condiciones cerradas. Mientras tanto, dos gráficos alineados, matriz y tarjeta explicativa local |
| Filtros globales y por dimensión | M | shared_filters, filtros de cada consulta, jerarquías y detalle. Existe ejecución explícita. Añadir recálculo al cambiar filtros, descartar respuestas tardías e invalidar explicaciones |
| Crear, abrir y editar | R | J/dashboard-intelligence.js:432,906,954,990. POST y PUT a dashboard/saved. Guardar configuración, versión, huella y revisión |
| Duplicar, eliminar y exportar | P | POST nuevo reutilizable para copia. DELETE disponible en backend. No se identificó un flujo completo de esas tres acciones en el selector revisado. Exportaciones analíticas y PDF del asistente no prueban exportación de este tablero |
| Actualizar fuentes | P | Una definición queda vinculada a una publicación. Volver a procesar, comparar esquema, publicar otra versión y migrar la referencia con aprobación |

**Ejemplo validado en E3.** Es solo el contenido de `definition` y usa identificadores del fixture. Para crear se requieren además `model_id`, `version`, `expected_snapshot_sha256` y `name`. Para editar se agrega `expected_revision`.

```json
{
  "widgets": [
    {
      "widget_id": "ventas",
      "title": "Ventas por familia",
      "query": {
        "fact_source_id": "fact",
        "dimension_ids": [
          "family"
        ],
        "measure_ids": [
          "sales"
        ],
        "visualization": {
          "type": "column",
          "dimension_id": "family",
          "measure_id": "sales"
        }
      }
    }
  ],
  "layout": [
    {
      "widget_id": "ventas",
      "x": 0,
      "y": 0,
      "width": 6,
      "height": 3
    }
  ],
  "shared_filters": []
}
```

**P.** El planificador selecciona objetos permitidos del catálogo. El backend valida visualización, compatibilidad de dimensiones y filtros, series, coordenadas, colisiones y tamaño. Ejecutar todas las consultas con el mismo corte, comparar tarjetas, totales y detalle y comprobar el acceso efectivo antes de guardar. Renderizar solo con los componentes registrados y texto escapado. Prohibir HTML, JavaScript, Python, SQL, URLs ejecutables y plantillas expresivas del proveedor. Mantener alertas como condiciones tipadas sobre resultados. Vincular cada frase a una consulta y celda. Para exportar, regenerar con la misma revisión, filtros y autorización y proteger texto interpretable como fórmula.

Un modelo publicado y un Dashboard guardado son efectos distintos. Crear por defecto una definición nueva tras mostrar audiencia y versión. Una definición guardada puede ser visible en la empresa. No usar ese almacenamiento como borrador privado sin comprobar su política. Duplicar con nueva identidad. Al cambiar filtros, incluir corte y filtros en la clave, cancelar la consulta anterior y mostrar solo el resultado más reciente. Si cambian fuentes, conservar la versión anterior hasta que la nueva supere las mismas pruebas.

## 7. Arquitectura propuesta · AREX Autonomous Data Intelligence Engine

**P.** Añadir una capa dentro de FastAPI que coordine los servicios existentes. Mantener el mismo asistente, identidad, selector de proveedor, registro y políticas. El modelo de lenguaje propone una intención y una lista cerrada de pasos. El servidor valida permisos, compila dependencias, ejecuta, compara y decide si publicar. Los adaptadores llaman a los servicios Python. No encadenar solicitudes HTTP internas con credenciales reenviadas ni exponer al modelo las 184 operaciones.

```mermaid
flowchart TD
  UI["Botón · texto · voz transcrita"] --> I["1 Interpretar objetivo"]
  I --> C["2 Verificar identidad, empresa, proyecto y revisión"]
  C --> F["3 Inspeccionar fuentes autorizadas"]
  F --> P["4 Proponer plan y mapeos"]
  P --> G["5 Validar dependencias, grano y presupuesto"]
  G --> R["6 Evaluar riesgos y permisos"]
  R --> A{"7 ¿Hay autorización suficiente?"}
  A -->|Falta decisión| W["Pausa persistida y explicación"]
  W -->|Respuesta| C
  A -->|Sí| E["8 Ejecutar servicios en copia de trabajo"]
  E --> V{"9 ¿Resultados conciliados?"}
  V -->|No| B["Bloqueo y evidencia de diferencias"]
  V -->|Sí| K["10 Calcular indicadores y comprobar totales"]
  K --> D["11 Preparar Dashboard y ejecutar consultas de prueba"]
  D --> H{"12 Validar audiencia, revisión y permiso de publicar"}
  H -->|Falta permiso| W
  H -->|Aprobado| S["Guardar versión y definición de forma controlada"]
  S --> T["13 Explicar resultados verificados y abrir Dashboard"]
  DB[("PostgreSQL · ejecución, pasos y eventos")] -.-> E
  E -.-> DB
  H -.-> DB
  W -.-> DB
```

### Contratos y responsabilidades

| Adaptador propuesto | Entradas verificadas y servicio que reutiliza | Salida y condición para avanzar |
|---|---|---|
| Resolver proyecto | ID seleccionado, versión esperada y actor del servidor → projects.get_project, list_project_sources | Manifiesto por fuente y autorización efectiva. Sin contexto único, pedir selección |
| Inspeccionar | Referencias del manifiesto → access_source, profile_dataframe y lectura de catálogo | Perfil minimizado y candidatos con evidencia. No cambiar datos |
| Proponer modelo | Perfil, grano y claves candidatas → detect_relationship_candidates, validate_key_relationship, validate_model | Grafo sin ambigüedad, informe de excepciones y diferencias con modelo vigente |
| Preparar y ejecutar | Receta tipada y dependencias → validate_pipeline_graph, diagnose_join, execute_pipeline, analyze_quality | Artefactos derivados, conteos de entrada y salida, huellas y reglas satisfechas |
| Compilar análisis | Objetivo, calendario, medidas y denominadores → compile_indicator, validate_catalog, build_query_plan | Consulta autorizada, estimaciones de tamaño y fuentes reales |
| Conciliar | Consulta compilada → run_query, controles independientes y comparación del grano | Resultado trazable, diferencias y bloqueo si exceden tolerancia |
| Publicar modelo | Borrador aprobado → model_registry, validación y publicación | Referencia inmutable de versión. Reutilizar versión exacta si ya existe |
| Componer y guardar | Configuración permitida → DashboardDefinition, consultas del modelo, create_saved_dashboard o update_saved_dashboard | Nueva identidad o revisión confirmada. Comparar nuevamente con la previsualización |
| Explicar y navegar | Referencias a cifras certificadas y definición guardada → eventos business y navegación existente | Texto y voz con referencias y acceso comprobado al abrir |

**Orden efectivo.** Generar un plan de lectura antes de calcular. Si una transformación cambia claves o tipos, volver a perfilar y validar antes de fijar el modelo. La previsualización del tablero puede usar el motor del proyecto en la copia de trabajo. El constructor de Dashboard requiere una publicación real. Tras autorizar, validar y publicar modelo si falta, reejecutar contra esa versión, comparar y solo entonces guardar la definición. Si el segundo efecto falla, dejar constancia de la versión creada, no duplicarla ni ocultar esa publicación. Proponer la recuperación al usuario. Evitar cualquier promesa de atomicidad entre transacciones ya separadas.

Cada paso declara identificador, operación permitida, versión de contrato, referencias de entrada, dependencias, costo máximo, precondiciones, efecto esperado, riesgo, comprobaciones y salida tipada. El compilador rechaza ciclos, IDs inventados, campos extra, dependencias incompatibles y cambios fuera del plan. El asistente solo solicita planificar, consultar estado, aclarar, pedir aprobación o cancelar. La transición que consume una autorización debe ser controlada por el servidor y verificable sin confiar en la respuesta del modelo.

## 8. Una sola experiencia para botón, texto y voz

**P.** Ubicar **Automatizar con AREX IA** junto al selector de proyecto en Consolidación, visible con explicación cuando falte una fuente válida. Habilitar al confirmar permiso de lectura y al menos una fuente cargada y legible. Permitir explorar un proyecto temporal y exigir guardado consentido o una versión persistente para tareas recuperables. Nunca seleccionar otra empresa o todas sus fuentes por defecto.

```text
Consolidación de Datos    [Proyecto ▾]    [Automatizar con AREX IA]

Objetivo     [Analiza ventas y rentabilidad por familia este año…]
Fuentes      [✓ Ventas] [✓ Artículos] [□ Inventario]     Revisar 2 fuentes
Opcionales   [Comercial ▾] [Período ▾] [Detalle ▾] [Indicadores ▾]
Autonomía    (●) Asistido   ( ) Semiautomático   ( ) Automático
Destino      Vista previa privada   ·   Publicación pendiente
             [Ver plan y datos que se enviarán]    [Cancelar]
```

La frase libre basta para iniciar una propuesta. Completar solo campos deducibles y mostrar las inferencias. En voz, enseñar la transcripción y resolver dudas sobre fechas, nombres o cantidades. Enviar ambas entradas al mismo contrato estructurado. Una grabación no prueba identidad ni habilita acciones por sí sola. En propuestas sensibles reutilizar el desafío de voz existente y requerir la misma decisión autenticada, con alcance y vigencia visibles. Descartar respuestas de voz asociadas a una revisión anterior.

| Solicitud por cualquier canal | Decisión esperada |
|---|---|
| Consolidar todos los archivos y crear Dashboard comercial | Enumerar las fuentes del proyecto, confirmar exclusiones y preparar ventas, tendencia y participación |
| Rentabilidad por cliente, familia y vendedor | Comprobar costos y dimensiones compatibles. Si faltan, ofrecer ventas y explicar qué falta |
| Cruzar inventario y ventas | Alinear producto, almacén y fecha. Evitar sumar saldos de días distintos |
| Finanzas de los últimos doce meses | Resolver fecha de corte, meses cerrados, moneda y calendario. No suponer resultado operativo con ventas solas |
| Oportunidades de compra | Reutilizar Proyectado con demanda, existencias, tránsito y plazos. Mostrar escenarios sin emitir órdenes |
| Actualizar un Dashboard | Identificar tablero, diferencias de fuentes y modelo y versión anterior. Presentar nueva versión antes de reemplazar |
| Explicar oportunidades | Releer consultas exactas autorizadas y separar variación observada de hipótesis causales |

### Autonomía y progreso

| Acción | Asistido | Semiautomático | Automático |
|---|---|---|---|
| Resolver acceso, estimar costo y evaluar seguridad | Siempre | Siempre | Siempre |
| Leer y perfilar lo seleccionado | Aprobación de etapa | Dentro del plan | Dentro del plan |
| Probar transformaciones reversibles y relaciones inequívocas en copia | Aprobar cada etapa | Avanzar con reglas satisfechas | Avanzar bajo política y presupuesto |
| Calcular, validar y crear vista previa privada | Aprobar por etapa | Automático tras controles | Automático tras controles |
| Elegir entre significados dudosos, aceptar excepción de calidad o cambiar proveedor | Pausa | Pausa | Pausa |
| Publicar un modelo nuevo o tablero nuevo | Aprobación expresa | Aprobación expresa | Solo con autorización previa específica de destino, operación, versión y audiencia. De lo contrario, pausa |
| Reemplazar, ampliar audiencia, borrar o alterar datos sensibles | Confirmación puntual si el rol lo permite | Igual | Igual. Deshabilitado en primera entrega |
| Acceso cruzado, ejecución arbitraria, cálculo sin base o cruce inseguro | Bloquear | Bloquear | Bloquear |

**P.** Mostrar una bandeja minimizable que sobreviva a navegación. Recuperar la tarea por su ID y autorización vigente. Mostrar etapa actual, lista de pasos terminados, fuentes analizadas, relaciones encontradas y rechazadas, transformaciones, indicadores, advertencias, errores, duración del servidor y última señal. Ejemplo de formato «Perfilando fuentes · 3 de 8 terminadas · 2 advertencias». Solo usar fracciones si existe denominador real. Para trabajo indeterminado, mostrar actividad y tiempo, sin porcentajes. Distinguir pausa, cola, ejecución y cancelación pendiente. Mostrar parciales únicamente de ramas comprobadas, con revisión, alcance y exclusiones visibles, sin presentarlos como tablero final. Cambiar de empresa cierra la vista de eventos y borra los datos locales de ese contexto.

## 9. Persistencia, ejecución asíncrona y recuperación

**C.** backend/api/routes/consolidation.py:849–862 usa BackgroundTasks. Cn/executions.py:255–277 marca con `server_restart` las ejecuciones activas que no reconoce localmente. No las reanuda. **Hipótesis de riesgo** en varias réplicas, la ausencia en el registro local podría confundirse con una interrupción. Requiere prueba con dos procesos. La afinidad no demuestra que exista un único consumidor.

**P.** Para la primera versión, una cola persistente en PostgreSQL y un consumidor acotado en el servicio existente. No introducir Redis, Celery ni almacenamiento adicional sin medir. La siguiente estructura es conceptual, sin DDL ni migraciones.

| Registro lógico | Datos mínimos e invariantes |
|---|---|
| Ejecución | Identificador, actor, empresa o espacio personal, proyecto, revisión, objetivo minimizado, canal, modo, plan y huella, presupuesto, estado, solicitud de cancelación, fechas. Unicidad de clave idempotente por ámbito, actor y proyecto |
| Paso | Ejecución, paso y versión, dependencias, huellas de entrada y salida, contador de intentos, titular y caducidad de reserva, generación, error tipado, referencia de artefacto. Un solo efecto por clave de operación |
| Decisión | Actor, permiso verificado, acción y destinatarios, huella del plan, versiones y fuentes, vencimiento, uso único y motivo. Invalidar tras cambio de alcance |
| Evento | Ejecución y secuencia creciente, etapa, conteos, tiempos y código seguro. Permitir reconexión desde el último evento recibido |
| Resultado y efecto | Referencias a artefactos versionados, consulta normalizada, filtros, moneda y unidad, controles y tolerancias, modelo y tablero creados. Evitar duplicar fuentes y guardar secretos |

1. Crear tarea mediante una futura ruta de ejecuciones de proyecto. Responder HTTP 202 con ID y enlace de estado. Repetir la clave con los mismos parámetros devuelve la misma tarea. Mismo identificador y contenido distinto produce conflicto. Proponer lectura de estado, eventos SSE reanudables, decisión y cancelación. Ninguna de estas rutas integrales existe hoy.
2. Aplicar estados en cola → preparando → en ejecución → validando → publicando → completada. Permitir espera de aclaración, permiso o clave, cancelación solicitada, cancelada, fallida y desactualizada. Impedir transiciones incompatibles con control de versión del estado.
3. Reservar un paso listo en transacción corta con `FOR UPDATE SKIP LOCKED`, plazo renovable y generación creciente. Aplicar esa técnica solo a la selección de trabajo, como indica [PostgreSQL para consumidores de colas](https://www.postgresql.org/docs/current/sql-select.html). Liberar la conexión antes de pandas o el proveedor. El consumidor sin reserva vigente no puede confirmar. Comprobar identidad, membresía, revisión, plan y cancelación al reclamar y al confirmar.
4. Reutilizar `arex_agent_runtime` con contexto de actor verificado. Resolver tareas autorizadas sin dar al consumidor lectura global del contenido de las empresas. Si se necesita un índice de disponibilidad compartido, limitarlo a referencias opacas y validar aparte la delegación en cada ámbito. Si no se puede demostrar delegación limitada, pausar hasta reautenticación. No almacenar el JWT para repetirlo después.
5. Guardar un punto de recuperación por etapa validada. Hacer atómicos efecto y recibo cuando compartan transacción. Para efectos ya separados, verificar identidad y huella del recurso antes de repetir. Un resultado incierto exige conciliación. No repetir publicaciones a ciegas. No reutilizar resultados de otro proyecto o versión.
6. Propuesta inicial de dos reintentos adicionales con espera creciente y variación aleatoria solo para lecturas transitorias, dentro del presupuesto. Para datos contradictorios, permisos revocados, cambio de revisión, límites o costo desconocido, detenerse y pedir decisión. Cancelar entre pasos y dentro de lotes. Si ya se confirmó un efecto, registrarlo y explicar las opciones de recuperación.
7. Tras reinicio, leer reservas vencidas, verificar artefactos y continuar desde la primera dependencia pendiente. No reanudar un paso que precise una API Key perdida hasta que el usuario la aporte en la configuración existente. Recuperar eventos por secuencia con consulta periódica como alternativa a SSE. Tras inactividad del contenedor no hay garantía de ejecución inmediata. Para continuidad sin tráfico, evaluar un disparador programado de la infraestructura existente o un consumidor dedicado solo si la prueba de disponibilidad lo exige.

## 10. Seguridad, privacidad y aislamiento

**C.** backend/security.py:23–63 verifica el token mediante Supabase Auth. `get_current_user` exige aceptación de privacidad. backend/api/routes/arex.py:97–149 comprueba contexto y rol y asigna reautorización. A/registry.py:161–226 comprueba membresía cuando existe la función de reautorización, herramientas, tamaño de argumentos, campos reservados, fórmulas en escrituras, esquemas y políticas. A/policy.py:7–30 mantiene capacidades inicialmente permisivas en memoria. No usarlas como concesión suficiente para una tarea de larga duración.

**C.** Cn/projects.py:121–131 comprueba propietario y empresa. A/storage.py:65–94 usa transacción, rol local de ejecución, actor, ámbito, nivel de acceso, límite SQL de seis segundos y bloqueo consultivo. En `supabase/migrations/20261221000200_dashboard_saved_definitions.sql:36–92` la lectura está condicionada por ámbito y membresía, la inserción por actor, nivel y modelo y las modificaciones por titular o administrador con condiciones adicionales. S/dashboard_intelligence.py:317–370 comprueba revisión para actualización y borrado. No equiparar privacidad del proyecto y visibilidad del tablero. El SQL local no demuestra el estado desplegado. Los antecedentes de [A, B y C](AREX_EJECUCION_SUPABASE_ABC.md) y [compatibilidad de D](AREX_COMPATIBILIDAD_CLOUDFLARE_ETAPA_D.md) son históricos. Mantener D fuera de esta decisión.

**C.** backend/api/routes/arex.py:42–47,259,389–428 y A/providers.py:57–138 resuelven claves por usuario y proveedor en memoria, con preferencias y posible respaldo. No están ligadas por sí mismas a una empresa. Un cambio de réplica puede perderlas. La voz envía audio al proveedor configurado para transcripción. El chat puede enviar texto, historial y resultados. A/intelligence.py:50–76 limita a 20 filas y desplazamiento 50.000. Puede enviar etiquetas de grupo, medidas, registros agregados, totales y comparaciones. El detalle de esa rama queda para la pantalla. Otras herramientas pueden enviar códigos de artículos y datos de planes. El recorte y las expresiones de ocultación no garantizan anonimato.

| Control propuesto | Decisión verificable |
|---|---|
| Identidad y autorización | Resolver actor desde autenticación. Verificar permiso sobre cada fuente, modelo, evento, tablero, exportación y tarea al leer y escribir. Validar que todas las referencias pertenezcan al mismo ámbito. Rechazar empresa cambiada, usuario bloqueado o revocación |
| RLS | Probar lectura e inserción, actualización, eliminación y políticas de comprobación con usuarios reales de desarrollo. Rol de ejecución sin privilegios administrativos ni BYPASSRLS y distinto del propietario de las tablas, según las [reglas de PostgreSQL](https://www.postgresql.org/docs/current/ddl-rowsecurity.html). Repetir con conexiones reutilizadas |
| API Key personal | Usar exclusivamente la clave configurada por ese actor para el proveedor permitido. Confirmar destino y cambio de proveedor también en voz. Sin clave, pausar. Nunca enviarla en argumentos, persistirla en tareas o registrarla. No agregar bóveda hasta justificar ejecución desatendida |
| Salida al proveedor | Lista positiva de metadatos, alias locales, tipos, estadísticas y agregados suficientes. Suprimir identificadores personales, texto libre de celdas y grupos pequeños según política. Limitar audio, historial y retención. Mostrar resumen de lo que se enviará |
| Archivos e instrucciones | Tratar celdas, cabeceras, nombres y resultados como datos no confiables. No permitir que cambien permisos, herramientas ni destinos. Validar referencias contra el manifiesto, rechazar contenido activo y neutralizar fórmulas al exportar |
| Aprobaciones | Vincular a actor, ámbito, objetivo, huella de plan, cambios, audiencia y caducidad. Rechazar repetición o revisión distinta. Confirmación conversacional ambigua no ejecuta |
| Resultados | El proveedor devuelve referencias a métricas y descripciones. El servidor inserta números, signos, unidades y períodos desde resultados certificados. Bloquear afirmaciones numéricas huérfanas también en voz. Separar hechos, hipótesis y sugerencias |
| Registro y retención | Registrar ID de petición y tarea, política, versión, herramienta, costo, tiempo, comprobaciones, autorizaciones y efecto. Excluir audio, claves, muestras y mensajes crudos. Definir retención por empresa y purga de derivados temporales sin tocar originales |

## 11. Capacidad y operación

**C.** Límites de código y valores por defecto del árbol local. Verificar los efectivos en un entorno de desarrollo equivalente. No son promesas de rendimiento ni cuotas verificadas de la cuenta.

| Recurso | Límite observado | Consecuencia |
|---|---|---|
| Cn/ingestion.py:17–25 | 10 archivos, 20 MiB cada uno, 50 MiB por solicitud. Descomprimido 128 MiB individual y 256 MiB total. 3.000 entradas Excel, 250.000 filas y 250 columnas | Prevalidar archivos comprimidos, estimar expansión y procesar por lotes |
| Cn/projects.py:24–31,106–131,286–295 | Temporales con TTL de 30 min, 24 proyectos en el registro, 4 temporales por usuario, 40 fuentes, 96 MiB por DataFrame, 256 MiB por proyecto y 768 MiB totales | Caducidad y rechazo de admisión. No contar con expulsión LRU de proyectos para liberar memoria |
| S/data_sessions.py:92,148,250,443–499 | Registro ordenado, caducidad, protección de sesiones en uso y movimientos al final | Diferente del almacenamiento de proyectos. Materializar referencias persistentes para reanudar |
| Cn/storage.py:18–22 | 64 MiB por instantánea, 128 MiB por proyecto, 5 millones de celdas, 20 proyectos persistentes por usuario | Una fuente admisible en RAM puede exceder el límite al guardar |
| Cn/transforms.py:14–21 y executions.py:24–26 | 100 pasos, 1 millón de filas, 1.000 columnas, 5 millones de celdas, 96 MiB de resultado y 128 MiB de grafo. Por defecto 2 ejecuciones y 1 por empresa en el proceso | Aplicar el mínimo de los límites y reservar memoria para copias intermedias |
| Cn/analytics/engine.py:32–36,1561 y backend/config.py:25–28 | 1 millón de filas, 128 MiB, 10.000 grupos, 12 tablas, 2 consultas concurrentes por defecto | Deduplicar consultas equivalentes. No disparar doce widgets en paralelo |
| Cn/analytics/cache.py:14–60 | LRU de 64 entradas durante 90 s, 1 MiB por entrada, 16 MiB en total. Clave incluye actor, empresa, proyecto, revisión y consulta | Acelera repeticiones, no sirve de punto de recuperación. Reautorizar antes de servir |
| Dockerfile:2,14–24 e infra/start.py:43–44 | Python 3.12, usuario 10001, un proceso Uvicorn y concurrencia predeterminada de 16 | Medir contención entre CPU de pandas, chat y API. No confundir concurrencia HTTP con capacidad de cálculo |
| infra/proxy.js:26–45 e infra/worker.js:6,16,101–113 | Configuración de 1 a 16 réplicas, conexión compartida exigida para varias, afinidad y drenaje. Inactividad configurada en 30 min y límite de drenaje de 15 min | La afinidad no autoriza nada. Un despliegue o suspensión puede interrumpir trabajo. Comprobar [tipo y límites de Cloudflare Containers](https://developers.cloudflare.com/containers/platform/limits/) antes de dimensionar |

**P.** Paralelizar con límites solo perfiles independientes, validaciones de pares disjuntos y consultas sobre una misma versión inmutable. Secuenciar cambios de tipos antes de relaciones, transformaciones según el grafo, escrituras de una revisión, publicación de modelo y guardado de Dashboard. Una operación de escritura activa por proyecto como política inicial. Exigir cuotas globales por empresa, usuario y contenedor, sin multiplicarlas implícitamente por el número de réplicas. Mantener capacidad para consultas interactivas y cancelación.

Medir memoria residente máxima, expansión por tipo de archivo, CPU, espera, duración p50 y p95, bloqueos SQL, tamaño de artefactos, aciertos de caché, solicitudes al proveedor, tokens de entrada y salida y costo por tarea. Estimar costo por proveedor y modelo con tarifas configuradas y fecha de vigencia más audio por duración. Si se desconoce el consumo, reservar una cota antes de llamar o pausar. No enviar resultados repetidos en cada turno. Medir en Docker de desarrollo con una y dos réplicas antes de decidir sobre más procesos o una cola externa.

## 12. Riesgos y prioridades

P0 bloquea habilitar autonomía con efectos reales. P1 exige resolución antes del piloto correspondiente. P2 afecta confiabilidad operativa o comprensión. P3 es mejora posterior. Las condiciones preventivas son riesgos de diseño futuro. No se observó un acceso real entre empresas ni pérdida de datos en producción.

| Prioridad | Evidencia y riesgo | Medida y prueba de cierre |
|---|---|---|
| P0 | E1. Texto numérico sin hechos puede presentarse como resultado | Vinculación de cifras a consultas y rechazo de toda cifra de negocio sin respaldo, incluido audio |
| P0 | C, preventivo. Falta contrato de delegación y ámbito de proyecto. Una publicación puede ampliar audiencia | Control por recurso y acción, aprobación vinculada y pruebas negativas de empresa, propietario, rol, bloqueo y revocación |
| P0 | E2/E3. Una relación con huérfanos puede ser válida y 1:1 single admite recorrido contrario al diagrama | Definir semántica única, validar cobertura, duplicados y totales por hecho y moneda. Bloquear toda publicación con discrepancias |
| P0 | C, preventivo. Reinicio tras publicar y antes del registro final puede duplicar un efecto si se automatiza | Clave idempotente, recibo y prueba de interrupción en ambos lados de cada confirmación |
| P1 | C. Contexto de proyecto ausente y propuestas de detección pueden modificar estado | Contrato de lectura y copia aislada con prueba de huellas invariables |
| P1 | C. Políticas y claves en memoria, salida de etiquetas y filas agregadas al proveedor | Lista positiva, consentimiento y prueba de reinicio, proveedor alternativo y datos sensibles sintéticos |
| P1 | C. Guardar valida planes y admite modelos stale | Ejecutar widgets, bloquear versiones obsoletas no aprobadas y discrepancias entre Vista previa y Dashboard |
| P1 | C. Libro original binario no garantizado y límites distintos para guardar | Definir alcance de conservación, demostrar recuperación y admisión antes de iniciar trabajo persistente |
| P1 | C, preventivo. Recursos por proceso y tareas locales bajo varias réplicas | Pruebas de caída, competencia por la misma tarea, límites de memoria y equidad entre empresas |
| P1 | C, preventivo. Datos de archivo interpretados como instrucciones y salida activa | Probar que textos hostiles no amplían el plan ni generan código ejecutable o envíos indebidos |
| P2 | E2/C. Aviso de duplicados válidos y redondeo de evidencia | Etiquetas distintas para repetición válida, fila duplicada y error de unicidad. Mostrar base y precisión suficiente |
| P2 | C. Faltan duplicación, borrado y exportación completos en el constructor revisado | Flujos con permiso y revisión, exportación coherente con filtros y auditoría |
| P2 | C. Estado «API conectada» basado también en configuración | Distinguir configuración, última operación comprobada y destino efectivo antes de enviar datos |
| P3 | C. Combinados, mapas de calor y alertas personalizadas ausentes del contrato | Añadir tipos únicamente tras demostrar valor y pruebas de accesibilidad |
| P3 | E. Advertencias de bibliotecas y paridad 3.14 frente a 3.12 pendiente | Registrar advertencias por versión y repetir la regresión en imagen de desarrollo |

## 13. Estrategia de verificación y criterios matemáticos

**Ejecutado.** Véase el [anexo C](AREX_EVIDENCIA_AUTOMATIZACION_IA.md). Además del recorrido de código, se probó el transporte simulado, el contrato declarativo y el cálculo por dos accesos. E3 ejecutó una definición sobre una publicación simulada. Ambos accesos usan el mismo motor, por lo que la referencia independiente proviene de E2. No hubo prueba de un agente que publica desde cero.

**P. Ensayo integral pendiente.** En dos empresas de desarrollo, crear proyecto con Excel y CSV conocidos, elegir hojas, guardar, abrir y solicitar el mismo objetivo por botón, texto y voz. Comparar el manifiesto de pasos ya normalizado, permitir solamente las acciones aprobadas y validar la vista previa. Guardar modelo y tablero nuevos, cambiar filtros, exportar, interrumpir y recuperar en una segunda réplica. Repetir con el mismo identificador y sesión renovada. Intentar leer eventos, fuentes, detalle y exportaciones desde la otra empresa. Comparar los resultados de la interfaz manual, la automatización y un cálculo independiente sobre el origen, con SQL de control o pandas sin reutilizar el plan del motor.

| Escenario de desarrollo | Prueba de aceptación |
|---|---|
| Archivos y grano | CSV, XLSX, XLSM, hojas ambiguas, encabezados desplazados, fechas regionales, SKU 000101, líneas frente a cabeceras. Preservar tipo y valor o pedir decisión |
| Relación correcta | 288 filas, seis claves, 282 repeticiones válidas, cero huérfanos. Mantener total y conteo por moneda tras enriquecer |
| Relaciones problemáticas | Probar orientación en ambas direcciones, none, both, compuestas, clave parcial nula, maestro duplicado, caminos alternativos, ciclo y N:N. Rechazar pérdidas o multiplicación no explicadas |
| Granularidades incompatibles | Combinar ventas, inventario y presupuesto mensual. Totales por hecho antes de alinear. Un saldo diario no se suma durante el mes |
| Calidad y datos incompletos | Faltan costos, unidades, identificación, tasa de cambio o fecha fiscal. Entregar únicamente indicadores válidos y detallar dependencias |
| Cálculos | Contrastar SUM, AVG, MIN, MAX, filas, no nulos y distintos. Revisar subtotales no aditivos, cero, devoluciones, períodos bisiestos, comparativas, filtros combinados y participación paginada |
| Dashboard | Comparar tarjetas, tablas, detalle, ranking, interpretación, filtro global y exportación. Cambiar fuente y rechazar huella o revisión obsoleta |
| Autorización | Propietario, analista, lector, administrador, empresa cruzada, usuario bloqueado y sesión expirada. Denegación sin fuga de metadatos, incluso en caché y eventos |
| Privacidad y proveedor | Capturar localmente solicitudes simuladas con identificadores señuelo. Comprobar que no salen datos prohibidos, que no se reusa otra clave y que se respeta el tope ante consumo ausente |
| Carga y concurrencia | Ensayar por debajo, en el límite y sobre cada cuota. Dos solicitudes idénticas, dos empresas y dos réplicas. Una sola publicación y rechazo controlado sin caída de sesión ajena |
| Caídas y cancelación | Interrumpir antes y después de cada efecto, perder SSE, vencer reserva, cancelar durante ETL y cambiar de rol durante una pausa. Recuperación desde artefacto válido o pausa explícita |
| Predicción y recomendaciones | Evaluación cronológica fuera de muestra frente a referencia, historial insuficiente, faltantes y cambios estructurales. Informar incertidumbre y bloquear recomendaciones sin base |

**P. Regla de aprobación.** Igualdad exacta de identificadores, cardinalidad, conteos y versiones. Importes comparados con Decimal y redondeo de moneda acordado en el mismo nivel, sin tolerancia arbitraria para pérdidas de filas. Para participaciones comparar a seis decimales con la referencia antes del formato visual. Solo exigir suma 100 % a una partición exhaustiva y disjunta del denominador, considerando redondeo. Verificar signos, unidades y fecha de corte. Diferenciar nulo de cero. Conservar por ejecución el manifiesto, consulta, resultado de control, discrepancia, tolerancia, decisión y versión de reglas. Una sola discrepancia crítica bloquea publicar.

## 14. Ruta de implementación para aprobación posterior

**P.** Estimación preliminar en jornadas de ingeniería y QA, con interfaces existentes, un dominio comercial inicial y disponibilidad de entorno de desarrollo. No es calendario comprometido. Alta incertidumbre en coordinación multiempresa, autorizaciones y pruebas de reinicio. Las ampliaciones de visualización, custodia binaria y entrenamiento predictivo quedan fuera de la primera versión.

| Fase propuesta y alcance | Complejidad y esfuerzo | Dependencias | Criterio de salida |
|---|---|---|---|
| F0. Referencias de control y política | Media, 3–5 jornadas | Dueño de datos, muestras aprobadas, definición de visibilidad y reglas de dirección | Casos patrón firmados, acceso de dos empresas en entorno aislado y criterios de bloqueo acordados |
| F1. Contexto, herramientas de lectura y botón de previsualización | Media, 5–8 | F0, manifiesto tipado y política por recurso | Misma intención por tres canales, proyecto correcto, consulta sin escrituras, aclaración ante ambigüedad y ninguna cifra sin referencia |
| F2. Modelo y preparación en copia | Alta, 8–13 | F1 y corrección de discrepancias de relaciones | Borrador editable, relación simple y compuesta verificadas, rechazo de N:N, originales idénticos y plan de calidad reproducible |
| F3. Catálogo y conciliación de ventas | Alta, 5–9 | F2 y contratos de negocio | Ventas por familia, margen si procede, comparativos y tres denominadores coinciden con referencia independiente. Explicaciones trazables |
| F4. Ejecución persistente y permisos | Muy alta, 10–16 | F0–F3 y aprobación separada de diseño de persistencia y RLS en desarrollo | Duplicados, cancelación, reinicio, pérdida de clave, revocación y dos consumidores sin acceso cruzado ni efectos repetidos |
| F5. Modelo publicado y Dashboard asistido | Alta, 6–10 | F3–F4, registro de modelos, audiencia aprobada | Crear y reabrir tablero nuevo, comparar cada widget, conservar anterior y recuperar fallo parcial. Cambiar filtros sin resultados obsoletos |
| F6. Semiautomático y piloto | Alta, 6–10 | F5 y pruebas de carga, costos y privacidad | Avanzar solo en acciones seguras, parar ante dudas y demostrar límites de recursos, recuperación y uso por voz en desarrollo |
| F7. Automático acotado y expansión | Muy alta, 8–15 para primer piloto | F6, reglas por empresa, presupuesto y autorización explícita | Sin P0 ni P1 abiertos del ámbito habilitado, auditoría de cada efecto y capacidad de deshabilitar ejecución futura sin perder proyectos |

F4 puede diseñarse tras F0 en paralelo con F1–F3. La primera escritura autónoma debe esperar las pruebas conjuntas. Tras el piloto, añadir inventario y compras y luego métricas financieras avanzadas, RFM, ABC/XYZ y predicción solo si cada dominio tiene dueño, calidad suficiente y casos de control. Evaluar costo y volumen de trabajo antes de ampliar infraestructura.

**Decisión final.** Revisar primero F0 y F1. El mayor ahorro está en conservar el motor, el Modelador, el registro de publicaciones, el asistente y el constructor de Dashboard. La inversión principal es demostrar que cada acción está autorizada y cada resultado puede reproducirse incluso tras interrumpir el proceso. Esta entrega termina en el diseño. No se autoriza ni inicia la implementación con este informe.

## Addendum · Estado al 27 de diciembre de 2026

Este addendum actualiza el estado descrito en la auditoría histórica del 23 de diciembre; no sustituye sus hallazgos ni convierte la documentación de fases anteriores en certificación de producción.

- En el árbol local ya existen los componentes F0–F4 documentados, F5 para publicar un Dashboard limitado a ventas agregadas y F6 de consulta semántica. F6.1 permite crear medidas declarativas temporales en una copia validada del catálogo y ejecutarlas con el motor existente. F6.1.1 puede reconciliar independientemente algunos totales escalares; esa conciliación aritmética no aprueba la definición empresarial ni certifica la medida.
- Las rutas F5 son `POST /api/v1/arex/project-runs/{id}/dashboard-preview` y `POST /api/v1/arex/project-runs/{id}/dashboard`. La función está bloqueada por defecto y depende de `AREX_F4_LOCAL=1` y `AREX_F5_LOCAL=1`; su esquema SQL vive en el laboratorio de pruebas, no en una migración remota.
- El laboratorio local F4–F5 (`py -B -m backend.tests.privacy_local_lab --f5`) y las regresiones PostgreSQL pasaron en desarrollo, incluidos RLS, permisos, persistencia/reanudación y recorrido con Chromium. Esto acredita únicamente ese laboratorio efímero: las banderas permanecen apagadas por defecto y no equivale a habilitación ni certificación de producción.
- Se ejecutaron las pruebas del plan semántico, vista de proyecto y publicación de Dashboard; los resultados y límites de F6.1.1 se registran en [F6](AREX_AUTONOMOUS_F6_DESARROLLO.md). Permanecen pendientes aprobación/persistencia/versionado de medidas, descubrimiento semántico avanzado, memoria conversacional, orquestación multi-herramienta, el flujo integral de preparación, autonomía por modos, dominios no cubiertos, actualización/exportación de Dashboard y auditoría/RLS en un entorno desplegado.

### Arquitectura y fases siguientes

Se mantiene la arquitectura propuesta en el apartado 7: interfaces de texto, voz y Consolidación alimentan un mismo orquestador; el plan se valida con identidad, ámbito, revisión y permisos en el backend; adaptadores invocan servicios existentes; los motores calculan; controles independientes concilian; y solo después una acción autorizada persiste o publica. El modelo no obtiene acceso a SQL, Python, JavaScript ni a los archivos completos.

| Próximo tramo | Resultado verificable y barrera de avance |
|---|---|
| Cerrar F5 local | Aprobado en el laboratorio efímero actual; repetir ante cambios en el código F4–F5 o el esquema SQL. No requiere ni permite usar producción. |
| F6 · Consulta semántica inicial | Implementada parcialmente: **Analizar con AREX**, chat y voz comparten la ruta de proyecto; el plan abierto requiere consentimiento puntual, valida medidas efímeras y reconcilia algunos totales escalares con cálculo independiente. La definición temporal sigue sin certificación empresarial; faltan aprobación/persistencia, conversación con estado y acciones de Dashboard. |
| F7 · Preparación y modos | Integrar relaciones, calidad y transformaciones reversibles; definir los modos asistido/automático/avanzado con autorizaciones comunes y resultados de referencia. |
| F8 · Dominios adicionales | Añadir medidas de clientes, vendedores, inventario, compras y finanzas únicamente con catálogo, granularidad y definición empresarial validados. |
| F9 · Dashboard dinámico | Reutilizar consultas verificadas para filtros conversacionales, nuevas visualizaciones y exportación; exigir aprobación para cambios persistentes/audiencias compartidas y conservar revisiones previas. |
| F10 · Certificación integral | Cubrir aislamiento, revocación, RLS, archivos hostiles, límites, concurrencia, cancelación, recuperación, privacidad de proveedor y regresión independiente; revisar habilitación por separado. |

**Decisión de este corte:** el laboratorio local F4–F5 pasó, pero sus banderas siguen cerradas por defecto. F6.1 calcula medidas nuevas solo en memoria; F6.1.1 puede reconciliar ciertos valores, pero no certifica el significado empresarial ni persiste esas medidas. No constituye autonomía integral certificada y no se debe activar producción ni ampliar operaciones con efectos persistentes hasta cerrar las barreras indicadas.

## Addendum · Primer incremento de automatización de Consolidación · 28 de diciembre de 2026

- Al abrir un proyecto y después de agregar, vincular o quitar fuentes, Consolidación consulta el perfil global existente (`POST /api/v1/consolidation/projects/{id}/profile`). También lo actualiza después de materializar o quitar una salida de ETL y después de publicar una fuente derivada de Datos Maestros. No se crea un motor nuevo ni se modifican las fuentes originales.
- Resumen y Fuentes muestran filas, columnas, tipos y sugerencias semánticas, nulos, cardinalidad y claves candidatas. La vista automática solo retiene y presenta metadatos seleccionados: no muestra valores frecuentes o muestras de celdas; limita la tabla inicial a 40 columnas por fuente y remite al Perfilado de Datos para el detalle.

## Addendum · Informe inicial automático en Consolidación y Dashboard · 28 de diciembre de 2026

- Tras perfilar el proyecto, `POST /api/v1/consolidation/projects/{id}/analytics/auto-report` reutiliza descubrimiento semántico, dimensiones temporales y `analytics_engine.run_query`. No llama al proveedor generativo, no ejecuta código generado, no altera fuentes ni guarda medidas, catálogo, relaciones o tableros.
- El primer alcance calcula agregados aditivos explícitos reconocidos (ventas netas/brutas, costo de ventas, descuentos, devoluciones, importe/cantidad de compras y unidades vendidas), además de beneficio y margen preliminares solo cuando ventas y costos están en la misma fuente, completos, con costos no negativos y una moneda ISO única, explícita y completa. Los demás indicadores de las 57 plantillas no se consideran automáticamente disponibles.
- Genera hasta dos gráficos categóricos de baja cardinalidad por fuente usando columnas de esa misma fuente. No infiere joins, no mezcla hechos ni se basa en relaciones propuestas. Las agrupaciones incompatibles, campos ambiguos, importes sin moneda confirmada, saldos semiaditivos y otras definiciones no seguras quedan en la lista de exclusiones.
- Límites de ejecución: 250.000 filas por fuente, 1.000.000 de filas acumuladas, 12 fuentes analizadas, 20 categorías por dimensión y 36 widgets. El borrador aparece en Resumen de Consolidación y, al seleccionar un proyecto persistente, en Dashboard → Origen del análisis → Consolidación de Datos.
- KPIs y gráficos se etiquetan como calculados, no certificados; se muestran concentraciones del grupo de mayor agregado y señales de nulos como observaciones, no explicaciones causales. El usuario puede refrescar el informe. La revisión se verifica antes y después del cálculo; un cambio concurrente invalida el resultado.
- El origen de Consolidación del Dashboard presenta este informe de trabajo, pero no lo guarda automáticamente como Dashboard persistente ni lo publica. Aprobación, persistencia, relaciones seguras entre fuentes y automatización multidominio siguen pendientes; la autonomía integral no se declara completada.
- Validación de este incremento: 79 pruebas de Consolidación, analítica, perfil inicial, Dashboard y origen automático aprobadas; `node --check` y `git diff --check` pasan. Persisten advertencias conocidas de `Starlette/httpx`, una advertencia `SettingWithCopy` preexistente y avisos de conversión LF/CRLF. No se usaron proveedor real, datos empresariales, migraciones ni servicios de producción.
- En el incremento de perfilado inicial, una clave candidata no se confirmó como relación y una sugerencia semántica no creó una medida. El informe automático posterior descrito arriba sí calcula los candidatos compatibles, sin cambiar esos controles.
- Regresión focal del incremento de perfilado inicial: 41 pruebas aprobadas, incluida Chromium del flujo de carga y el contrato del perfil global. Esa evidencia no incluye ni certifica el informe automático añadido posteriormente.

**Siguiente incremento:** mostrar propuestas de relaciones con cardinalidad, cobertura, claves sin correspondencia y riesgo de multiplicación, sin confirmarlas automáticamente; después mapear las plantillas KPI disponibles contra evidencia y dependencias del catálogo, y preparar visualizaciones de borrador desde resultados reales.
