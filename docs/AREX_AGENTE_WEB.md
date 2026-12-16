# AREX operativo en FastAPI y JavaScript nativo

## Auditoría y decisiones

La ejecución web parte de `app.py`, las rutas de FastAPI y `frontend/native/js`. Antes del primer agente web el asistente tenía cinco declaraciones de Gemini, selección del resultado más reciente, evaluador matemático con AST, una cola de propuestas de Proyectado y una tarjeta de confirmación. Faltaban caducidad efectiva, selección por versión, límites de llamadas individuales, edición del dataset desde el chat y eventos para otros módulos.

`backend/security.py` valida al usuario en Supabase. `projected_settings.py` aporta la validación de membresía y el cliente sujeto a RLS. `data_sessions.py`, `projected_sessions.py` e `integration.py` mantienen sesiones temporales dentro del proceso. El editor conserva copia original, historial y un respaldo. El motor de compra procede de `core/proyectado.py`. Dashboard y Forecasting ya incluyen caché por versión. Vendedores, En vivo, Edición y Reportes pueden tener cargas propias. El router, el cliente REST/SSE, la grabación y la síntesis pertenecen al cliente nativo.

`core/arex.py` y `core/arex_herramientas.py` dependen de Streamlit. `core/edicion_arex.py` prepara planes para el flujo heredado. La web usa el prompt compartido, el servicio del editor y los motores de cálculo. Las funciones de ejecución de código del flujo heredado quedan fuera del registro web. Se mantuvieron la interfaz de login, React y Streamlit sin cambios.

## Revisión operativa del 15 de diciembre de 2026

La copia auditada ya incluía el paquete arex_agent, propuestas temporales, pruebas, registro de funciones, transcripción, síntesis, SSE y adaptadores de servicios. La línea base de esta revisión pasó 135 pruebas. La ejecución final de backend/tests y tests/test_arex_agent_browser.py mediante py completó 142 pruebas en 36,50 segundos, con siete advertencias previas de Starlette, Pandas y NumPy. Node verificó la sintaxis de los seis archivos JavaScript modificados. Se conservaron la fachada y los servicios de negocio. La revisión detectó que el contexto confundía la búsqueda de Proyectado con una selección, el orden no llegaba a la consulta paginada, los filtros de Dashboard no se reflejaban en todas las estadísticas y el PDF del chat siempre describía la carga. Vendedores, En vivo y Reportes tenían suscripciones vacías. El flujo de compra pronosticada exigía enumerar los códigos de antemano.

El contexto ahora acepta `projection_view` con búsqueda, dimensiones, solo compra y orden. Para las búsquedas y ediciones con `current_view` se vuelve a calcular la selección sobre la versión completa en el servidor. `previous` reutiliza las condiciones del último conjunto de la misma fuente y conversación. La tarjeta muestra los criterios resueltos. Una búsqueda no constituye una clave única. Para actualizar un registro el conjunto debe contener exactamente una coincidencia.

El análisis de riesgo evalúa la disponibilidad proyectada dividida por la media mensual de ventas de los últimos períodos M elegidos y convierte la cobertura a días de 30 por mes. Compara el resultado con el plazo de entrega. Solo prioriza filas con demanda positiva. Se trata de una señal de riesgo, no de una fecha garantizada de quiebre. El cálculo de Proyectado trata ventas mensuales vacías como cero. La propuesta ordena por días sin cobertura y pronostica hasta ocho códigos únicos con la fuente original y su mapeo. Forecasting utiliza el historial que admite el modelo. El horizonte es de uno a tres meses. En la compra por riesgo, una fuente parcial, ambigüedad o fallo de pronóstico impide cerrar el plan. Las cantidades se calculan con el motor de compras, incluidos mínimos y múltiplos. La tarjeta permite inspeccionar riesgo, método, WAPE si está disponible, demanda y ajustes antes de confirmar. La inversión presupone costos comparables en una misma moneda y no convierte divisas.

El PDF de ventas e inventario toma los indicadores y series disponibles del Dashboard sobre la fuente completa con detección de columnas y granularidad mensual. Cada visualización incluye hasta doce puntos. Las líneas muestran los últimos períodos. Los filtros de pantalla y los mapeos manuales no se transfieren al PDF. El PDF de ajustes compara la cantidad vigente con la original y destaca los doce mayores cambios absolutos. Para incluir tablas solicita profundidad Analítica o Detallada. El informe es local, descriptivo y no equivale a un historial permanente.

## Arquitectura

El contrato de chat añade selección, pestaña, mapeos, filtros, versiones y conversación opcionales. El servidor obtiene la identidad del token, valida propiedad y ámbito, comprueba las versiones y construye un contexto acotado. En clientes nuevos se exige el resultado seleccionado. El último resultado queda como compatibilidad para consultas antiguas sin identificador de conversación.

El registro valida parámetros con Pydantic. El orquestador limita el turno a 12 llamadas, comprueba un plazo de 120 segundos entre pasos y detiene repeticiones o fallos. El SDK tiene desactivada la ejecución automática. Se emiten mensajes SSE de texto, interfaz y propuesta. El navegador interpreta un conjunto cerrado de destinos y controles con el router nativo. Desactivar el contexto deja disponible la navegación simple.

El agente entrega una propuesta final por turno. La confirmación consume su identificador bajo bloqueo y vuelve a comprobar los permisos y la versión. Los cambios agrupados se preparan antes de reemplazar la copia temporal. Las inserciones, eliminaciones y recálculos estructurales requieren propuestas separadas. La publicación del Dashboard se actualiza después del cambio en Proyectado y puede fallar por separado. Un aviso indica ese caso.

## Herramientas por módulo

| Módulo | Herramientas |
| --- | --- |
| Dashboard y artículos | `analizar_dashboard`, `consultar_columna_dashboard`, `consultar_kpi`, `analizar_inventario`, `analizar_ventas`, `analizar_compras`, `buscar_articulos`, `detectar_anomalias`, `comparar_periodos`, `generar_grafico`, `consultar_grafico`, `aplicar_filtros_dashboard`, `proponer_grafico_dashboard` |
| Proyectado | `ranking_ventas`, `analizar_proyectado`, `consultar_columna_proyectado`, `proponer_cambios_proyectado`, `simular_compra`, `priorizar_quiebres`, `resumir_ajustes`, `filtrar_proyectado`, `exportar_proyectado` |
| Preparación de datos | `editar_datos`, `transformar_datos`, `enviar_a_proyectado` |
| Forecasting y compras | `pronosticar`, `abrir_pronostico`, `proponer_compra_pronosticada`, `proponer_compra_por_riesgo` |
| Vendedores y En vivo | `analizar_vendedores`, `analizar_en_vivo` |
| Relaciones e integración | `consultar_relaciones`, `consultar_fuentes`, `diagnosticar_integracion`, `proponer_integracion` |
| Reportes y navegación | `preparar_reporte`, `navegar` |

`editar_datos` y `proponer_cambios_proyectado` aceptan `add_value_column`, `add_formula_column`, `set_value`, `replace_value`, `add_row`, `update_row`, `update_rows`, `conditional_update`, `delete_rows`, `multiply_values`, `increase_percentage` y `decrease_percentage`. Proyectado también admite `recalculate_rows` sobre la fuente completa. La asignación individual exige coincidencia única. Los cambios masivos pueden reutilizar criterios guardados con `previous`. La búsqueda devuelve diez filas por página. Los gráficos agrupan sobre la fuente completa y muestran hasta 24 puntos.

El motor conserva Sugerido de compra y separa Cantidad ajustada, Motivo del ajuste y Diferencia de compra. Los KPI de sugeridos siguen describiendo el motor. El ajuste aplica las reglas de lote del proveedor. Los insumos calculados están protegidos. Para cambiar stock o costo de una proyección, edita la fuente y vuelve a calcular. La inserción en Proyectado exige un código único presente en el cálculo de la fuente original vigente y ausente del resultado. Para códigos nuevos incorpora primero los datos reales en la fuente. Los escenarios son temporales.

## API

En esta revisión se incorporó `POST /api/v1/arex/reports/pdf`. Requiere un token y el cuerpo preparado por la herramienta con target, version, company_id cuando corresponda, topic, company, project, objective y depth. Valida propiedad, membresía y versión al descargar. La consulta de Proyectado recibe order y descending antes de paginar. La exportación admite expected_version. Deshacer con selected=true usa el resultado elegido y verifica su propietario, empresa y versión. Los clientes anteriores conservan la protección ante cambios del último resultado.

Se amplió `POST /api/v1/arex/chat/stream`. Se conservaron `POST /api/v1/arex/actions/{proposal_id}/apply`, `DELETE /api/v1/arex/actions/{proposal_id}` y `POST /api/v1/arex/projected/undo`. En cancelación empresarial se envía `company_id` en la consulta.

* Nuevo `POST /api/v1/arex/data/undo` con `dataset_id`, `version` y `company_id` cuando proceda.
* Nuevo `GET /api/v1/arex/history` con filtro opcional `company_id`. Devuelve hasta 100 acciones propias del ámbito.
* Los formularios de carga e integración y el alta de conexión admiten la empresa. El análisis de Dashboard acepta filtros de igualdad por columna. Las descargas usan el PDF y las exportaciones existentes al pulsar el control de la respuesta.

## Seguridad y operación

Se adoptó una política conservadora para el agente de empresa. Solo `admin_empresa` y `analista` pueden preparar y confirmar cambios. Las sesiones personales solo admiten datos personales propios. La comprobación de rol utiliza `obtener_contexto_usuario`. Las fuentes antiguas sin empresa deben cargarse de nuevo para usarlas con una empresa. No hay herramienta para cambiar permisos, claves, reglas persistentes o configuración de conexiones.

La memoria usa criterios por usuario, empresa, conversación, fuente, resultado y versiones. Se conservan hasta 256 selecciones durante 15 minutos. El historial circular admite 2000 eventos sin valores de celdas. Se retienen hasta 50 propuestas, durante 10 minutos, con un presupuesto de 128 MiB para copias preparadas. Se descartan las vencidas al acceder a la cola. Se guarda un único respaldo de datos o resultado. La integración, el envío de fuente y la incorporación de gráficos carecen de deshacer del agente.

Usa un solo proceso de aplicación para el almacenamiento actual. Reiniciar borra propuestas, acciones, gráficos y selecciones. En despliegues con varios trabajadores se necesita un almacén compartido de sesiones, versiones y propuestas con confirmación transaccional y un registro duradero. Guardar solo las propuestas fuera del proceso dejaría los DataFrames inaccesibles para otros trabajadores.

El modelo recibe contexto, agregados y muestras limitadas. Hay exclusión de columnas sensibles conocidas y redacción de patrones de credenciales. Los filtros de texto no garantizan la detección de secretos colocados en columnas arbitrarias. Revisa qué fuentes se autorizan para Gemini. El agente no recibe las credenciales de las conexiones ni una herramienta para enviar SQL o código. La cancelación del navegador interrumpe la recepción y la síntesis. Una llamada síncrona ya iniciada puede finalizar en el servidor.

## Verificación local

Desde la carpeta `analizador_compra`, utiliza las variables y configuración de Supabase y Gemini descritas en el README. La verificación se realizó con Python 3.14 del lanzador `py`.

```powershell
py -m pytest backend/tests tests/test_arex_agent_browser.py -q
py -m uvicorn app:app --host 127.0.0.1 --port 8010
```

Abre [AREX local](http://127.0.0.1:8010/), inicia sesión, selecciona la empresa y carga un inventario en Datos Lineal. Verifica que los nombres de columna coincidan con tu archivo.

1. «Busca los artículos de marca Toyota y ordénalos por Stock». Después, «De esos, muestra los que tengan Stock inferior a cinco».
2. «Aumenta el costo de esos artículos un 10 %». Revisa la muestra. Primero cancela, repite la petición, confirma y deshaz.
3. «Agrupa el Stock por Marca y genera un gráfico». Después, «Propón guardar ese gráfico en el resumen».
4. «Envía esta fuente a Proyectado». Confirma, revisa mapeos y calcula. Prueba «Simula 30 días de lead time y compara la inversión».
5. Con histórico suficiente, «Pronostica tres meses de demanda para A-1 y prepara una propuesta de compra con ese pronóstico». El límite es de ocho códigos únicos por propuesta. El motor usa la media mensual pronosticada y conserva los demás parámetros de la proyección.
6. «Abre el Dashboard de ventas». Prueba el micrófono, revisa la transcripción y envíala. Comprueba la lectura en voz alta. El micrófono requiere un origen seguro o localhost.
7. Con archivos ya abiertos en Integración, «Diagnostica la unión por SKU y prepara una propuesta conservando la primera coincidencia». Revisa duplicados y cardinalidad antes de confirmar.

La pregunta «¿Cuál es la marca y el artículo más vendido en Proyectado?» se resuelve localmente con la herramienta registrada de ranking. Se suman unidades por marca y por código de forma independiente, sobre todas las filas. Si solo está seleccionado el archivo, se identifica expresamente esa fuente. Si el resultado explícito ha vencido, vuelve a calcularlo antes de consultar. Los rankings con condiciones específicas también pueden solicitarse a Gemini.

La verificación automatizada incluye FastAPI en memoria, Gemini simulado y una prueba de Chromium con Playwright. Node verificó la sintaxis de los módulos nativos. No se hicieron llamadas a Gemini, Supabase ni bases empresariales reales. La prueba de navegador cubre selección, propuesta, confirmación, eventos, deshacer y navegación. Queda pendiente la validación manual de audio, modelos y roles de producción.

### Pruebas de aceptación adicionales

1. Con una fuente con SKU, Stock y columnas M.12 a M.1, calcula Proyectado. Solicita «Ordena por Sugerido de compra, de mayor a menor y filtra por marca Toyota». Comprueba el orden en la segunda página. Solicita «Incrementa 10 % el sugerido de estos productos filtrados». Revisa los criterios y descarta la propuesta.
2. Solicita «Analiza los últimos seis meses y prepara una compra a 90 días para los artículos en riesgo». Revisa días sin cobertura, método, evidencia y advertencias. Confirma, pide «Resume los ajustes» y luego «Genera un PDF analítico de los ajustes para la empresa Demo, proyecto Compras, objetivo revisar pedidos». Comprueba que deshacer invalida la descarga anterior.
3. En Vendedores con una columna Zona, pide «Compara la participación de vendedores en la zona Norte». En Integración pide «Diagnostica las coincidencias por SKU sin unir los archivos». En En vivo verifica la última fecha. Los filtros de Vendedores operan sobre la consulta del agente.

### Archivos de esta revisión

Se crearon `planning.py` y `reporting.py` en `backend/services/arex_agent/`. Se actualizó esta guía y los siguientes archivos.

| Directorio | Archivos modificados |
| --- | --- |
| backend/api/routes | arex.py, projected.py |
| backend/schemas | arex.py, data_preview.py, projected.py |
| backend/services | arex.py, arex_tools.py, dashboard.py, projected.py, projected_sessions.py, reports.py, sellers.py |
| backend/services/arex_agent | analytics.py, changes.py, context.py, integration.py, modules.py, orchestrator.py, proposals.py, registry.py, selection.py |
| backend/tests | test_arex.py, test_arex_agent.py, test_arex_forecasting.py, test_arex_tools.py, test_data_editor.py, test_projected.py |
| frontend/native/js/modules | arex-chat.js, live.js, projected.js, reports.js, sellers.js |
| frontend/native/js/services | agent.js |
| core | arex_prompt.py |

## Inventario de cambios anterior

Creados en `backend/services/arex_agent/` los archivos `__init__.py`, `registry.py`, `context.py`, `orchestrator.py`, `proposals.py`, `audit.py`, `selection.py`, `changes.py`, `sales.py`, `analytics.py`, `values.py`, `integration.py` y `modules.py`. También se crearon `backend/services/series.py`, `frontend/native/js/services/agent.js`, `backend/tests/test_arex_agent.py`, `tests/test_arex_agent_browser.py` y esta guía.

| Carpeta | Archivos modificados |
| --- | --- |
| backend/api/routes | arex.py, data.py, integration.py, related_tables.py |
| backend/schemas | arex.py, dashboard.py, related_tables.py |
| backend/services | arex.py, arex_tools.py, dashboard.py, data_editor.py, data_preview.py, data_sessions.py, integration.py, projected.py, projected_sessions.py, related_tables.py |
| backend/tests | test_arex.py, test_arex_tools.py, test_arex_forecasting.py, test_projected.py, test_data_editor.py |
| core | arex_prompt.py, proyectado.py |
| frontend/native/js/services | active-dataset.js |
| frontend/native/js/modules | arex-chat.js, arex-page.js, configurations.js, dashboard.js, data-editor.js, data-lineal.js, integration.js, live.js, projected.js, related-tables.js, reports.js, sellers.js |

## Alcance pendiente

La integración SQL se limita a metadatos y sugerencias de relaciones de la conexión activa. Las uniones confirmadas se ejecutan sobre archivos. El diagnóstico de múltiples archivos estima cada unión respecto a la principal. El cálculo real valida también el tamaño intermedio. Vendedores y En vivo usan fuentes tabulares y dependen del mapeo disponible. En vivo se consulta bajo demanda. No hay vigilancia continua ni deduplicación de alertas entre turnos.

Las presentaciones disponibles son PDF ejecutivos del generador actual. Faltan diapositivas editables, informes específicos del historial de cambios y un optimizador global de presupuesto. El chat puede ordenar búsquedas y aplicar filtros de Dashboard y Proyectado. No todas las tablas de los módulos admiten ordenación o selección visual remota. Los pronósticos e integraciones dependen del esquema y de los modelos existentes. Los gráficos confirmados se conservan durante la vida del dataset, con un máximo de seis. La aplicación no mantiene una transacción distribuida entre módulos.
