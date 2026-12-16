# AREX 2.0 — Auditoría y arquitectura inicial

## Alcance de esta fase

Se revisó el checkout ubicado en `analizador_compra` (el directorio que contiene el `app.py` versionado), sus módulos Python, las dependencias, la navegación, el acceso a bases de datos, autenticación, las migraciones Supabase y los tests existentes. La carpeta interior homónima `analizador_compra/` es un duplicado no versionado; no se usa como raíz de la migración y se deja intacta.

El checkout tenía cambios locales preexistentes y archivos no versionados antes de esta fase. La base Streamlit, sus datos, migraciones y esos cambios se preservaron. No se copiaron ni expusieron credenciales; la configuración nueva permite cargar variables de un `.env` local.

## Inventario funcional y dependencias

| Área | Ubicación actual | Dependencias / reutilización para AREX 2.0 |
|---|---|---|
| Arranque y navegación Streamlit | `streamlit_app.py`, `ui/estilos.py` | `streamlit_app.py` conserva la interfaz heredada; `app.py` exporta la instancia FastAPI para Uvicorn. |
| Dashboard | `ui/dashboard.py`, `core/metricas.py`, `core/dashboard_datos.py`, `ui/graficos.py` | La interfaz nativa calcula el resumen de archivo y distribución de stock con `core.metricas`; los filtros/gráficos completos heredados siguen pendientes. Sin cambiar fórmulas. |
| Importación y edición | `ui/datos_lineal.py`, `core/carga.py`, `core/edicion_datos.py` | `core.carga` y las transformaciones puras de edición aceptan `DataFrame`; estado de cargas, historial y selección se gestiona en Streamlit. |
| Tablas y relaciones | `ui/tablas_relacionadas.py`, `database/relaciones.py`, `core/relaciones_estado.py` | La construcción de joins e introspección SQLAlchemy se reutilizan en FastAPI; conexión, navegación y relaciones manuales web viven en sesiones temporales ligadas al usuario, sin importar estado Streamlit. |
| Fuentes SQL | `database/conexion.py`, `database/consultas.py`, `ui/explorador_bd.py`, `ui/lectura_cache.py` | SQLAlchemy soporta PostgreSQL, SQL Server, MySQL y Oracle. Tablas relacionadas reutiliza estas conexiones con allowlist host/puerto y pool limitado del API; la pantalla heredada mantiene los valores de pool previos. |
| En vivo e integración | `core/en_vivo.py`, `core/integracion_datos.py`, `ui/en_vivo.py`, `ui/integracion_datos.py` | Las interfaces nativas conectan la integración multiarchivo y En vivo con sus servicios FastAPI; En vivo permite consulta SQL cada 30 segundos. Enlace de inventario y alertas Gemini siguen pendientes. |
| Proyectado y forecasting | `core/proyectado.py`, `core/forecasting.py`, `ui/proyectado.py`, `ui/forecasting.py`, `core/parametros.py` | La página nativa ya consulta, mapea y exporta resultados del servicio `core.proyectado`; los motores Pandas/NumPy permanecen sin cambios. Persistencia compartida sigue pendiente. |
| Vendedores y reportes | `core/vendedores/`, `ui/vendedores.py`, `core/reporte_ejecutivo.py`, `core/reporte_pdf.py`, `core/reporte_plantillas.py` | Vendedores se reutiliza desde FastAPI/React; reportes web usa la preparación estadística, plantillas y PDF heredados sobre una fuente temporal, sin acoplar la vista Streamlit. |
| Autenticación y empresas | `auth/`, `config/settings.py`, `database/supabase_client.py`, `supabase/migrations/`, `frontend/src/auth/` | El login web ofrece acceso, registro y recuperación con Supabase. FastAPI valida tokens en los módulos web migrados; membresías, roles, empresa activa y RLS aún requieren migración. |
| AREX IA y voz | `core/arex.py`, `core/arex_prompt.py`, `core/arex_herramientas.py`, `core/voz.py`, `ui/arex.py`, `ui/voz.py` | Se preservan las instrucciones y el modelo heredados en un módulo Python sin UI. AREX 2.0 ya tiene chat global con Gemini streaming e historial en memoria de navegación; herramientas/contexto de datos y entrada por voz siguen pendientes. |
| Medición y pruebas | `auth/metricas.py`, `core/medicion_lectura.py`, `tests/` | Hay mediciones de lectura, caché y rendimiento, además de 35 archivos `test_*.py` existentes. Deben conservarse y añadirse pruebas de equivalencia antes de mover cálculos. |

### Acoplamiento detectado

Los módulos centrales que importan Streamlit directamente incluyen `core/arex.py`, `core/arex_herramientas.py`, `core/estado.py`, `core/precalentamiento.py` y `core/relaciones_estado.py`. También dependen de Streamlit las vistas `ui/`, la autenticación `auth/`, `config/settings.py` y el cliente `database/supabase_client.py`. No se deben importar esos módulos desde el API sin primero separar su dependencia de `st.session_state`, `st.secrets`, fragmentos y reruns.

Candidatos de reutilización inicial sin adaptación visual: lectura/normalización en `core/carga.py`; tendencias y forecast en `core/forecasting.py`; motores de inventario en `core/proyectado.py`; motores de integración y señales en `core/integracion_datos.py` y `core/en_vivo.py`; cálculos en `core/dashboard_datos.py` y `core/vendedores/metricas.py`. Confirmar interfaces y resultados con pruebas antes de conectarlos.

No se localizó una implementación de ofertas en `core/` ni en `ui/` al buscar “oferta” y “cotización”. La ruta de navegación solicitada queda identificada como no localizada y no como funcionalidad heredada.

## Arquitectura inicial creada

```text
analizador_compra/
├── app.py                         # Exportador ASGI: backend.main.app
├── streamlit_app.py               # Arranque de la interfaz Streamlit heredada
├── auth/ core/ database/ ui/      # lógica y experiencia existente, sin reemplazos
├── backend/
│   ├── api/routes/                # salud, Datos lineal, edición, Dashboard, relaciones SQL, integración, En vivo, Proyectado, Vendedores y reportes
│   ├── schemas/                   # contratos tipados de datos, edición, relaciones SQL, integración, En vivo, Proyectado, Vendedores, reportes y Arex
│   ├── services/data_preview.py   # lectura temporal compartida con core.carga
│   ├── services/data_editor.py    # adaptación web de core.edicion_datos
│   ├── services/data_sessions.py  # sesiones temporales y snapshots por usuario
│   ├── services/related_tables.py # conexiones efímeras y operaciones SQL de solo lectura
│   ├── services/live.py           # adaptación de core.en_vivo para análisis autenticado
│   ├── services/projected.py      # adaptación de core.proyectado para análisis autenticado
│   ├── services/sellers.py        # adaptación de core.vendedores para análisis autenticado
│   ├── services/reports.py        # generación PDF con core.reporte_ejecutivo y core.reporte_pdf
│   ├── services/integration.py    # integración temporal con core.integracion_datos
│   ├── services/arex.py           # streaming Gemini con instrucciones del alcance web
│   ├── services/projected_sessions.py # resultados temporales, paginación y aislamiento por usuario
│   ├── services/dashboard.py      # resumen real con core.metricas
│   ├── security.py                # validación de tokens Supabase
│   ├── config.py                  # CORS y variables de entorno
│   ├── requirements.txt           # dependencias aisladas del backend
│   └── main.py                    # aplicación FastAPI
├── frontend/
│   ├── native/                    # cliente HTML/CSS/JavaScript nativo, servido por separado
│   │   ├── js/core/               # router, configuración y orquestación
│   │   ├── js/services/           # Supabase Auth y cliente REST/SSE/archivos
│   │   ├── js/modules/            # Datos lineal, Edición, Integración y Tablas relacionadas
│   │   ├── css/                   # base, componentes y layouts responsive
│   │   └── config.js              # variables públicas del browser (solo anon)
│   ├── src/api/                   # cliente HTTP
│   ├── src/components/            # shell, navegación y chat flotante Arex
│   ├── src/pages/                 # login y módulos migrados incrementalmente, incluidos Integración, En vivo, Proyectado, Vendedores, Reportes y Arex IA
│   ├── src/styles/                # tema, diseño adaptable, modo oscuro y chat Arex
│   └── package.json               # React, TypeScript, Router y Vite
├── backend/tests/                 # pruebas de API, Dashboard, datos, edición, relaciones SQL, integración, En vivo, Proyectado, Vendedores y Reportes
└── docs/arex_2_0_auditoria_arquitectura.md
```

La API conserva `GET /api/v1/health`, `POST /api/v1/data/preview` y `POST /api/v1/dashboard/summary`; `Datos lineal` añade `POST /api/v1/data/query`, `POST /api/v1/data/export` y `DELETE /api/v1/data/{dataset_id}`. La edición añade `GET /api/v1/data/editor/{dataset_id}`, `POST /api/v1/data/editor/{dataset_id}/operations`, `/undo` y `/reset`. Tablas relacionadas añade conexiones, catálogo, columnas y filas paginadas, navegación por llaves, sugerencias, alta/baja de relaciones manuales y vista previa de uniones bajo `/api/v1/related-tables/`. Integración ofrece creación/lectura de sesiones, selección de hoja y encabezado, diagnóstico, ejecución, consulta paginada, exportación CSV/XLSX y borrado bajo `/api/v1/integrations/sessions/`. En vivo ofrece `POST /api/v1/live/analyze`; Proyectado ofrece inspección SQL, cálculo, consulta paginada, exportación y borrado en `/api/v1/projected/`; Vendedores ofrece sugerencias de mapeo y análisis comercial/proveedores en `/api/v1/sellers/`; Reportes genera un PDF descargable en `POST /api/v1/reports/pdf`; Arex IA transmite texto desde `POST /api/v1/arex/chat/stream`. Las rutas privadas validan el bearer token con Supabase Auth. La carga lee mediante `core.carga`; las vistas previas limitan filas y las consultas devuelven solo la página solicitada.

La pantalla React `Datos lineal` permite elegir hoja/fila de encabezado, buscar texto literalmente sin distinguir mayúsculas en todas las columnas, paginar 25 filas por consulta y exportar a CSV todas las filas coincidentes. La fuente queda en memoria del proceso FastAPI, aislada por usuario, hasta usar Limpiar en Datos Lineal; salir de la pantalla no la elimina. Edición de datos reutiliza esa fuente y sus snapshots en memoria. Se mantienen el máximo de 2 fuentes por usuario/8 globales, el límite de 64 MiB por DataFrame y hasta 192 MiB estimados por sesión editada. La fuente se pierde si se reinicia el backend y no se comparte entre procesos/instancias; un despliegue con varios workers requiere almacenamiento temporal compartido antes de escalar.

La pantalla `Tablas relacionadas` ofrece cuatro vistas web: catálogo de relaciones, navegación entre registros por llaves, configuración y vista previa de `JOIN` (hasta 200 filas, con máximo de 5 tablas relacionadas y límite heredado de 50.000 para el conjunto completo) y un mapa relacional representado mediante tarjetas de nodos/aristas. La exploración pagina 25 filas y transfiere 50 columnas por defecto (selección configurable hasta 100). Reutiliza `database.relaciones` y `database.consultas`; no acepta SQL arbitrario ni escribe en la base. Las conexiones SQL pasan por una allowlist exacta host/puerto y sus engines usan pools pequeños; se aíslan por cuenta autenticada, máximo de 3 por usuario/12 globales, vencen tras 15 minutos de inactividad y se cierran explícitamente al desconectar. Credenciales y engines existen en memoria del proceso mientras la conexión está activa. Las relaciones manuales son temporales y se pierden al cerrar/vencer la conexión o reiniciar el backend; no se publica todavía el resultado del `JOIN` como fuente compartida para Dashboard/Datos lineal.

La primera etapa web de `En vivo` reutiliza `core.en_vivo` para tendencias, baja rotación, picos y zona de compra. Acepta una carga CSV/Excel temporal o una conexión SQL ya abierta en `Tablas relacionadas`; en SQL valida tabla y columnas, consulta en solo lectura hasta 5.000 filas ordenadas por fecha y actualiza cada 30 segundos mientras la página está abierta. La respuesta limita las tablas a 100 registros y la serie del gráfico a 366 días; las cargas y conexiones siguen siendo temporales por proceso. El enlace al inventario de `Datos lineal`, las alertas interpretadas por Gemini y la fuente de integración compartida no están migrados; la interfaz aclara que no calcula sugeridos sin inventario vinculado.

La etapa web de `Proyectado` reutiliza `core.proyectado.calcular_proyectado` sin alterar las fórmulas. Acepta un archivo CSV/Excel temporal o una conexión SQL ya abierta en `Tablas relacionadas`; admite mapeo de los 21 roles del módulo, histórico mensual y los parámetros de agrupación, equivalencias, efectividad, tránsito, servicio y ABC. Las consultas SQL son de solo lectura y limitan cada cálculo a 5.000 filas; las tablas de resultado se consultan en páginas de hasta 100 filas y se pueden exportar a CSV o Excel (Excel hasta 100.000 filas y 1.000.000 de celdas). Los resultados se aíslan por usuario y vencen tras 15 minutos; se limitan a 2 sesiones por usuario, 8 en total, 128 MiB por resultado y 384 MiB globales estimados. Las fuentes y resultados son temporales por proceso, sin persistencia ni publicación automática al Dashboard, Datos lineal o En vivo.

La etapa inicial web de `Vendedores` reutiliza `core.vendedores.mapeo` y `core.vendedores.metricas` para los bloques Comercial y Proveedores. Acepta cargas CSV/Excel temporales o conexiones SQL existentes; permite sugerir y ajustar campos, configurar extremos del histórico M.12–M.1, mostrar KPIs, series mensuales y rankings. SQL es de solo lectura, selecciona únicamente columnas mapeadas y limita el análisis a 5.000 filas; la respuesta omite las filas fuente y limita los rankings a 20. Las cargas/conexiones se aíslan por usuario y siguen siendo temporales; no se persiste el mapeo y esta etapa aún no migra fuentes guardadas de Configuraciones, exportaciones, integración multiempresa ni políticas de membresía/RLS.

La etapa inicial web de `Presentaciones y reportes` reutiliza `core.reporte_ejecutivo`, `core.reporte_plantillas` y `core.reporte_pdf`. La página carga CSV/Excel temporal, permite definir compañía, proyecto, responsable, objetivo, plantilla y profundidad y descarga un PDF con estadística descriptiva calculada sobre todas las filas válidas; las tablas/anexos muestran muestras limitadas y el nivel Ejecutivo obtiene un gráfico de frecuencias de valores observados. El archivo temporal se elimina al salir de la vista y también caduca por TTL. Esta entrega no reúne los gráficos y filtros del Dashboard Streamlit, no admite una fuente SQL directa y usa narrativa local, no Gemini; empresa activa/roles/RLS y persistencia de reportes siguen pendientes.

La etapa inicial web de `Integración de datos` reutiliza `core.integracion_datos` sin reemplazar sus fórmulas: admite CSV/Excel, cambio de hoja/fila de encabezado, selección de archivo principal, conectores compuestos, normalización, uniones LEFT/INNER/FULL OUTER, políticas de duplicados `all`/`first`/`last`, diagnóstico, vista paginada y descarga CSV/XLSX. Las sesiones autenticadas se limitan a 10 archivos, 20 MiB por archivo, 50 MiB de carga total, 192 MiB estimados por sesión y 64 MiB/1.000.000 de filas para el resultado; vencen tras 15 minutos, máximo 2 por usuario/8 globales, y permanecen en la memoria del proceso. La web todavía no ofrece revisión manual de duplicados, plantillas/historial de empresa ni publicación del consolidado a Datos lineal, Dashboard o Proyectado; el flujo Streamlit conserva esas funciones y no fue modificado.

La etapa inicial de `AREX IA` reutiliza la personalidad e instrucciones de `core/arex.py` mediante `core/arex_prompt.py`, sin importar Streamlit en la API. El chat React se monta en `AppShell`, por lo que permanece abierto al cambiar de módulo; permite arrastrar y redimensionar en escritorio, historial durante la navegación, respuestas Gemini por streaming y lectura con voces del navegador. La ruta protegida `POST /api/v1/arex/chat/stream` acepta hasta 4.000 caracteres y ocho mensajes previos; limita cada usuario a 10 solicitudes por minuto en cada proceso, lee `GEMINI_API_KEY` (o `GOOGLE_API_KEY`) solo en backend y permite configurar el modelo con `AREX_GEMINI_MODEL`. Esta etapa no envía datos, archivos, métricas o empresa al modelo, no ejecuta herramientas ni guarda historial en servidor; la entrada por voz está pendiente. Configurar `backend/.env` antes de usar el chat; para despliegues con varios workers, el límite debe migrarse a un almacén compartido.

## Decisiones de seguridad y compatibilidad

- Se conserva la aplicación Streamlit heredada en `streamlit_app.py`, junto con `auth/`, `database/`, `ui/`, migraciones y datos originales; no se eliminaron ni reemplazaron sus módulos. `app.py` exporta `backend.main.app` para Uvicorn. `core/arex.py` importa las instrucciones compartidas desde `core/arex_prompt.py`; las herramientas y flujos heredados siguen intactos.
- Las dependencias de FastAPI viven en `backend/requirements.txt`; React permanece en `frontend/` como reversa temporal y el cliente nativo de `frontend/native/` no necesita Node ni un runtime UI.
- El login web existente usa las variables públicas `VITE_SUPABASE_URL` y `VITE_SUPABASE_ANON_KEY`. El backend valida los bearer tokens mediante Supabase Auth con `SUPABASE_URL` y `SUPABASE_ANON_KEY`; no requiere ni expone `service_role`.
- `VITE_API_BASE_URL` solo configura la URL pública del API. No añadir secretos de Supabase, Gemini o SQL a variables `VITE_*`.
- Configurar `AREX_DB_ENDPOINT_ALLOWLIST` como lista separada por comas de pares exactos `host:puerto` (IPv6 entre corchetes, por ejemplo `[::1]:5432`). El ejemplo queda vacío: si no se configura, el backend rechaza crear conexiones; restringir también la salida de red del servidor a los destinos de bases aprobados.
- En esta etapa, `database/conexion.py` solo añade parámetros opcionales de pool para los engines web (los defaults usados por Streamlit no cambian); `database/relaciones.py` corrige la comparación de llaves numéricas grandes para evitar pérdida de precisión. `streamlit_app.py` conserva la interfaz y las vistas `ui/`; `app.py` es el punto de entrada ASGI.
- La API protege los módulos migrados con autenticación y aísla cargas/conexiones por cuenta, pero aún no aplica membresías, empresa activa, roles ni políticas multiempresa/RLS. Antes de desplegar para varias empresas, incorporar esa autorización además del aislamiento por usuario.
- `Datos lineal` y `Edición de datos` siguen usando fuentes temporales independientes. En Tablas relacionadas las relaciones manuales y engines se conservan solo en memoria; falta persistencia multiempresa, compartir el resultado SQL con los otros módulos y compatibilidad distribuida entre workers. No usar credenciales `service_role` en el API o navegador.
- Los resultados de `Proyectado` se guardan en memoria del proceso, separados por usuario, con TTL de 15 minutos y topes de sesiones/memoria; no se comparten entre workers y no se publican a otros módulos.
- Las sesiones de `Integración de datos` retienen archivos y DataFrames en memoria del backend con límites documentados; usar almacenamiento compartido y autorización por empresa antes de despliegues multiworker/multiempresa.
- `AREX_CORS_ORIGINS` permite configurar los orígenes del frontend; el valor de desarrollo solo autoriza localhost. Ajustarlo al dominio exacto en despliegues.
- La auditoría inicial describía el frontend nativo como servidor separado. El flujo actual ya no usa ese servidor: FastAPI sirve esa carpeta y las API desde el mismo origen; consulta la sección de ejecución local actualizada al final.

## Estado y siguientes etapas

Hecho: `app.py` exporta FastAPI y `streamlit_app.py` mantiene la interfaz heredada. `frontend/native/` ofrece HTML/CSS/JavaScript nativo para autenticación, Datos lineal, Edición, Integración, Tablas relacionadas, Dashboard inicial, En vivo, Proyectado, Vendedores, Reportes y AREX IA; `frontend/src/` se conserva como reversa temporal. Los servicios reutilizan las rutas/motores Python existentes: `Proyectado` incluye fuentes CSV/Excel o SQL, parámetros, mapeo, KPIs reales, paginación y exportación; Vendedores incluye los bloques Comercial y Proveedores con fuentes temporales/SQL, históricos, validaciones y rankings; Reportes genera PDF mediante plantillas/estadística existente; Arex IA transmite Gemini por SSE sin herramientas ni contexto de datos.

Pendiente: autorización completa con empresa activa, membresías, roles y RLS; persistencia multiempresa de relaciones manuales, integración y mapeos de Vendedores; revisión manual de duplicados, plantillas/historial y publicación del consolidado desde Integración; publicar uniones SQL a otros módulos; almacenamiento compartido multiworker; enlazar inventario y alertas Gemini en En vivo; Dashboard avanzado y forecasting; Reportes con fuentes SQL y gráficos/filtros; AREX IA conectada a fuentes/herramientas, entrada por voz e historial persistente; exportación y comparación avanzada de Vendedores; Configuraciones completas, análisis comparativo de ofertas, pruebas de rendimiento y despliegue. La vista `Mapa` nativa lista nodos/aristas en tarjetas, no replica el diagrama Graphviz interactivo de Streamlit.

### Verificación de la migración incremental

- En la etapa inicial, `py -m pytest backend\tests -q` aprobó 8 pruebas de disponibilidad, CORS, autenticación, lectura CSV/Excel, selección de hoja/fila y límites.
- En Dashboard y Datos lineal, `py -m pytest backend\tests tests\test_dashboard_datos.py -q`: 40 pruebas y 6 subtests aprobados, incluyendo búsqueda/paginación, exportación en varios bloques, aislamiento por usuario, vencimiento de caché y agregados autenticados. Se mantiene una advertencia deprecada de Starlette/httpx en `TestClient`.
- En edición, `py -m pytest backend\tests tests\test_edicion_datos.py -q`: 44 pruebas aprobadas, incluida la cobertura de las once operaciones, aislamiento, versiones, confirmaciones, deshacer y conservación del original. Se mantiene la misma advertencia de Starlette/httpx.
- En Tablas relacionadas, `py -m pytest backend\tests\test_related_tables.py -q`: 7 pruebas aprobadas para autenticación, allowlist host/puerto, aislamiento, catálogo, paginación, navegación, `JOIN`, alta/baja manual y serialización precisa de llaves grandes. Se mantiene la advertencia de Starlette/httpx.
- En `En vivo`, `py -m pytest backend\tests\test_live.py backend\tests\test_related_tables.py -q`: 12 pruebas aprobadas, incluida autenticación, aislamiento de cargas, mapeo automático, columnas SQL inválidas y consulta acotada ordenada por fecha.
- En `Proyectado`, `py -m pytest backend\tests\test_projected.py -q`: 5 pruebas aprobadas, con equivalencia de KPIs frente al motor heredado, autenticación, filtro/paginación, exportación CSV/Excel con límite de celdas, inspección y límite SQL, aislamiento y rechazo de columnas no válidas.
- En `Vendedores`, `py -m pytest backend\tests\test_sellers.py -q`: 5 pruebas aprobadas para detección de mapeo, equivalencia de métricas/rankings, límite SQL, aislamiento de conexión y validación de columnas.
- En `Reportes`, `py -m pytest backend\tests\test_reports.py tests\test_reporte_ejecutivo.py -q`: 26 pruebas aprobadas para generación PDF, nivel Ejecutivo, validación de parámetros, aislamiento entre usuarios y compatibilidad con el motor legado.
- En Integración de datos y la API existente, `py -m pytest backend\tests tests\test_integracion_datos.py -q`: 80 pruebas aprobadas, incluida la lectura CSV/Excel, elección de hoja/encabezado, diagnóstico, uniones, reglas de duplicados, privacidad, exportación y preflight CORS `PATCH`; los campos CSV conservan el tipo texto del lector heredado.
- En AREX IA, `py -m pytest backend\tests\test_arex.py -q`: 6 pruebas para autenticación, configuración de clave, validación de límites, eventos SSE, límite por usuario y aislamiento de instrucciones/contexto; el servicio usa un cliente Gemini simulado en la prueba, sin llamadas externas.
- Prueba conjunta final de los endpoints de las ocho áreas migradas: `py -m pytest backend\tests\test_data_preview.py backend\tests\test_data_lineal.py backend\tests\test_data_editor.py backend\tests\test_integration.py backend\tests\test_related_tables.py backend\tests\test_dashboard.py backend\tests\test_live.py backend\tests\test_projected.py backend\tests\test_sellers.py backend\tests\test_reports.py backend\tests\test_arex.py -q`: 68 pruebas aprobadas; permanece una advertencia deprecada de Starlette/httpx.
- La verificación conjunta `py -m pytest backend\tests tests\test_en_vivo_sondeo.py -q` resultó en 45 aprobadas y 1 fallida: el test heredado espera `ui.en_vivo._sondeo_sql_activo`, atributo que no existe; no se modificó esa interfaz para completar esta etapa web.
- `npm run build` no se pudo ejecutar en este entorno porque `node` y `npm` no están disponibles. Tampoco se probó contra un proyecto Supabase real ni con credenciales configuradas.
- En la etapa de frontend nativo, el host estático local respondió HTTP 200 para `index.html`, configuración, módulos JavaScript y hojas CSS; las pruebas FastAPI de salud/CORS/entrypoint (`4 passed`) y AREX protegido/SSE (`6 passed`) pasaron. No fue posible ejecutar JavaScript en navegador ni probar login/registro/recuperación contra Supabase porque no hay Node/npm, navegador automatizable ni credenciales de un proyecto.
- Para validar los contratos API reutilizados por el frontend nativo de Datos lineal, Edición, Integración y Tablas relacionadas: `py -m pytest backend\tests\test_data_preview.py backend\tests\test_data_lineal.py backend\tests\test_data_editor.py backend\tests\test_integration.py backend\tests\test_related_tables.py -q`: 40 pruebas aprobadas. Se añadió cleanup del dataset temporal de los tests de vista previa para evitar que consuman las dos plazas por usuario y contaminen las pruebas siguientes.
- La auditoría inicial registró pruebas de módulos y una prueba HTTP de la API separada. Esa evidencia es histórica y no representa el arranque unificado actual; para el estado vigente, consulta las comprobaciones de esta revisión.
- Pruebas heredadas seleccionadas para Edición, Integración, Proyectado, Vendedores, Reportes y En vivo: `93 passed`, `13 subtests passed`; quedan 34 advertencias numéricas de `statsmodels`. La suite heredada completa no se ejecutó; una ejecución previa registró 308 aprobadas, 2 fallidas y 2 omitidas, además de copias de tests duplicadas en la carpeta interna no versionada.
- El corte de Streamlit no se completó: no hay selector/contexto de empresa activo ni membresías/roles/RLS validados en cada operación, y el JavaScript nativo no se ejecutó en un navegador con Supabase real. Se conservan `streamlit_app.py`, Streamlit y sus dependencias; no usar la plataforma para datos compartidos multiempresa hasta cerrar esas comprobaciones.

## Ejecución local desde PyCharm (Windows)

1. Abrir como proyecto la carpeta `analizador_compra` que contiene `app.py`.
2. Instalar las dependencias del backend con `py -m pip install -r backend\requirements.txt`.
3. Iniciar la aplicación completa desde esa carpeta con `py -m uvicorn app:app --host 127.0.0.1 --port 8010 --reload`.
4. Abrir `http://127.0.0.1:8010`. FastAPI sirve el frontend nativo de `frontend/native`; los endpoints quedan bajo `/api/v1`, la salud está en `/api/v1/health` y la documentación en `/docs`. No es necesario iniciar Vite ni `http.server` para este flujo.
5. El frontend usa Supabase desde `frontend/native/config.js`; agrega `http://127.0.0.1:8010/` a Redirect URLs del proyecto Supabase. Las variables sensibles de Gemini y la validación API de Supabase permanecen en `backend/.env`.
6. Las conexiones PostgreSQL y otros orígenes SQL se abren desde el módulo Tablas relacionadas y siguen sujetas a `AREX_DB_ENDPOINT_ALLOWLIST`; no se modifican esquemas ni migraciones por esta unificación.
7. La interfaz anterior permanece disponible opcionalmente mediante `streamlit run streamlit_app.py`; no se inicia junto con el flujo JavaScript.
Variables de entorno nuevas: `AREX_CORS_ORIGINS` (orígenes externos autorizados, vacía para el mismo origen), `AREX_DB_ENDPOINT_ALLOWLIST` (pares host/puerto de salida permitidos), las claves públicas de servidor `SUPABASE_URL`/`SUPABASE_ANON_KEY` para validar tokens, `GEMINI_API_KEY` o `GOOGLE_API_KEY` y `AREX_GEMINI_MODEL`. No colocar claves privadas SQL/Gemini en `VITE_*`.
