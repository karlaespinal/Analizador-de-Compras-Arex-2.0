# Analizador de Compra

Aplicación heredada Streamlit + Pandas para el análisis de compras, en convivencia con AREX 2.0:
API FastAPI y un frontend HTML/CSS/JavaScript nativo en migración incremental.

**Estado:** `streamlit_app.py` mantiene la interfaz heredada; `app.py` exporta FastAPI; React se conserva como reversa y el frontend nativo vive en `frontend/native/`.

## Ejecutar

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
# Coloca tu clave en .env: GEMINI_API_KEY=tu_clave
streamlit run streamlit_app.py
```

Ejecuta el comando desde esta carpeta (ahí vive `.streamlit/config.toml` con el tema).

## Acceso SaaS con Supabase

AREX exige una sesión autenticada. En desarrollo, copia `.env.example` como `.env` y configura
`SUPABASE_URL`, `SUPABASE_ANON_KEY` y `SUPABASE_REDIRECT_URL`. No uses una clave `service_role`
en `.env`, Streamlit Secrets ni en el repositorio.

1. En Supabase, aplica `supabase/migrations/20261126000100_auth_multiempresa.sql` desde SQL Editor
   o con Supabase CLI. El trigger crea el perfil, la empresa, la membresía de administrador y una suscripción
   inicial `free/trial` al registrar un usuario con empresa; el nombre y país normalizados no pueden duplicarse.
2. Activa la confirmación de correo en **Authentication → Providers → Email** y agrega la URL local o
   de Streamlit Community Cloud a **URL Configuration → Redirect URLs**.
3. En las plantillas de correo, envía el hash de un solo uso a Streamlit, por ejemplo:
   `{{ .RedirectTo }}?token_hash={{ .TokenHash }}&type=email` para confirmación,
   `type=recovery` para recuperación y `type=invite` para invitación. La aplicación valida el hash y
   lo elimina de la URL después de procesarlo.
4. Enlaza el directorio con `supabase link --project-ref <ref-del-proyecto>` y despliega
   `supabase/functions/invitar-usuario` con `supabase functions deploy invitar-usuario`. Configura
   `SUPABASE_SERVICE_ROLE_KEY` como secreto de Edge Function en Supabase; la función la usa solo en
   servidor y nunca debe configurarse en Streamlit.
5. Para Streamlit Community Cloud, configura en **App settings → Secrets**:

   ```toml
   SUPABASE_URL = "https://your-project-id.supabase.co"
   SUPABASE_ANON_KEY = "your-public-anon-key"
   SUPABASE_REDIRECT_URL = "https://your-app.streamlit.app"
   ```

El usuario `Superadministrador AREX` no se asigna durante el registro. Asígnalo de forma controlada
desde SQL Editor después de confirmar el usuario:

```sql
update public.perfiles
set rol_global_id = (select id from public.roles where codigo = 'superadmin_arex')
where usuario_id = (select id from auth.users where lower(email) = lower('admin@tu-dominio.com'));
```

Las preferencias de la interfaz se guardan en `preferencias_usuario` por usuario y empresa, protegidas
por RLS. Los `DataFrame` de Excel/CSV y las conexiones SQL existentes siguen siendo temporales y propios
de la sesión; no se guardan como datos empresariales en Supabase. RLS protege las tablas de Supabase,
pero no filtra automáticamente tablas externas conectadas por SQLAlchemy. Antes de vender el servicio,
cada origen SQL debe usar credenciales limitadas a una sola empresa o migrarse a tablas Supabase con
`empresa_id` y políticas RLS equivalentes. La sesión se conserva durante la sesión activa de Streamlit;
si el navegador crea una sesión nueva puede ser necesario volver a iniciar sesión.

Para iniciar localmente después de configurar `.env`:

```powershell
py -m pip install -r requirements.txt
streamlit run streamlit_app.py
```

Para iniciar AREX JavaScript nativo (frontend y API en el mismo servidor), desde esta carpeta:

```powershell
py -m pip install -r backend/requirements.txt
py -m uvicorn app:app --host 127.0.0.1 --port 8010 --reload
```

### Perfil local de desarrollo analítico F6

Selecciona **AREX Desarrollo F6** en las configuraciones de ejecución de PyCharm o inicia desde PowerShell:

```powershell
.\start_arex_dev.ps1
```

Ambas opciones definen `AREX_F6_LOCAL=1` únicamente en el proceso local y enlazan Uvicorn a `127.0.0.1:8010`. También permiten que `python-dotenv` cargue la configuración local aunque el proceso padre tenga `PYTHON_DOTENV_DISABLED` activo; restauran ese ajuste fuera del proceso de AREX y no cambian los archivos `.env`. El script no termina servidores existentes: si el puerto está ocupado, detén el proceso anterior desde su terminal y vuelve a iniciarlo. Reiniciar puede perder proyectos y fuentes temporales conservados solo en memoria.

Comprueba el estado efectivo sin credenciales ni datos en `http://127.0.0.1:8010/api/v1/arex/f6-local`. El diagnóstico solo responde a clientes loopback en el puerto local 8010. La planificación generativa continúa requiriendo la API Key personal y el consentimiento explícito para cada solicitud.

Abre `http://127.0.0.1:8010`; FastAPI sirve `frontend/native` y la API queda bajo `/api/v1` (por ejemplo, `/api/v1/health` y `/docs`). Configura `supabaseUrl`, `supabaseAnonKey` y el retorno `http://127.0.0.1:8010/` en `frontend/native/config.js`; permite esa URL en las Redirect URLs de Supabase. El frontend y la API comparten origen y no requieren CORS local. Si se aloja el frontend en otro dominio, define solo sus orígenes HTTPS exactos en `AREX_CORS_ORIGINS`. La importación del SDK Supabase está fijada a CDN y requiere acceso de red.
## Estado del frontend JavaScript nativo

- Acceso: inicio de sesión, registro con datos de empresa, verificación/recuperación por correo y actualización de contraseña con Supabase Auth.
- Datos lineal: carga temporal CSV/Excel, vista paginada de 25 filas, búsqueda en todas las columnas y exportación CSV de los resultados coincidentes.
- Edición de datos: once transformaciones del motor Python, historial temporal, deshacer/restaurar, control de versión y exportación CSV.
- Integración de datos: fuentes temporales CSV/Excel, conectores compuestos, diagnóstico, uniones y exportación CSV/XLSX.
- Tablas relacionadas: conexiones SQL de solo lectura, catálogo, relaciones, navegación y previsualización limitada de uniones.
- Dashboard (resumen de KPIs y estado), En vivo (fuentes temporales/SQL y actualización SQL) y Proyectado (mapeo, cálculo, consulta y exportación) tienen una primera pantalla nativa conectada a FastAPI.
- Vendedores: análisis comercial y de proveedores con mapeo editable, series mensuales, rankings y validación de calidad.
- Reportes: configuración de cinco plantillas/profundidades y descarga PDF generada por el backend.
- AREX IA: chat global con streaming SSE, historial durante navegación y lectura de voz; todavía no consulta datos ni ejecuta herramientas.
- Configuraciones completas, entrada de voz, persistencia del historial y el análisis comparativo de ofertas permanecen pendientes; no se muestran datos ficticios.

## Probar con datos

1. Abre la pestaña **Datos lineal**.
2. Sube `datos_ejemplo.xlsx` (o pulsa **Cargar datos de ejemplo**, que genera los mismos datos al instante).
3. Vuelve a **Dashboard** para ver los indicadores, gráficos y tablas.

El archivo de ejemplo tiene dos hojas (`Datos` y `Léeme`) para probar también el selector de hoja y la
fila de encabezados. Se regenera con `python -m core.demo`.

## Pestañas de la aplicación heredada Streamlit

| Pestaña | Contenido |
|---|---|
| **Dashboard** | Filtros (procedencia, grupo, proveedor), 6 indicadores, gráficos y tablas «Productos que requieren atención» y «Familias de códigos similares». |
| **Datos lineal** | Importación de `.xlsx`, `.xlsm` y `.csv`, selector de hoja, fila de encabezados, búsqueda global, columnas visibles, descarga CSV/Excel y perfil de columnas. Espacio reservado para la conexión a base de datos. |
| **Tablas relacionadas** | Relaciones entre tablas de las bases conectadas: ver de qué depende cada tabla y qué la referencia, crear relaciones manuales, navegar fila a fila, unir tablas y cargar el resultado al análisis, y ver un mapa de relaciones. |
| **Configuraciones** | Empresa y moneda, parámetros de análisis, mapeo de columnas y conexiones a bases de datos. |
| **En vivo** | Monitor comercial independiente: conecta una tabla/vista SQL o carga Excel/CSV, asigna fecha/artículo/cantidad, analiza tendencias, baja rotación, picos y zona de compra. Las fuentes SQL se actualizan cada 30 segundos mientras la vista está activa; Arex genera alertas internas al detectar nuevas señales. |

## Cómo se reconocen las columnas

Al cargar datos, cada columna se asigna automáticamente a una función (código, stock, mínimo, máximo,
lead time, costo, procedencia, grupo, código similar, tendencia, sugerido…) según su nombre. Si tus
encabezados son distintos, corrígelo en **Configuraciones → Mapeo de columnas**; los gráficos que
no tengan su columna asignada muestran un aviso en lugar de fallar.

Las ventas mensuales se leen de columnas llamadas `Venta M-6` … `Venta M-1`.

## Estructura

```
app.py                  Exporta la aplicación ASGI de FastAPI (`app:app`)
streamlit_app.py        Punto de entrada de la interfaz heredada Streamlit
core/
  carga.py              Lectura de Excel/CSV, limpieza, detección de columnas (sin Streamlit)
  medicion_lectura.py   Métricas de tiempo, tamaño del DataFrame y RAM del proceso
  estado.py             Estado de sesión y callbacks de carga
  metricas.py           Agregaciones mínimas del dashboard
  demo.py               Datos de ejemplo y generador del Excel
ui/
  estilos.py            CSS y componentes (encabezado, KPIs, tarjetas)
  lectura_cache.py      Caché de 30 s para vistas/metadatos SQL con invalidación manual
  graficos.py           Gráficos Altair con estilo unificado
  dashboard.py · datos_lineal.py · configuraciones.py
.streamlit/config.toml  Tema y límite de carga (200 MB)
```

## Siguiente etapa

- Nuevos módulos en `core/` (lead time, mínimos/máximos, sugeridos, predicción, rotura) que consuman el
  DataFrame y el mapeo de columnas ya existentes.
- Una fuente de base de datos que devuelva un DataFrame y pase por `core.carga.limpiar` y `detectar_mapeo`,
  igual que el Excel.


## Agente IA Arex (Google Gemini)

Arex es un chatbot flotante (esquina inferior derecha, con pulso suave y saludo al iniciar) disponible en Dashboard, Datos lineal y Configuraciones.
Selecciona el contexto que deseas analizar y consulta sobre compras, inventario, proveedores
y estadísticas. Arex recibe un resumen del DataFrame, el mapeo de columnas, filtros del
Dashboard, alertas calculadas y una muestra limitada de registros. No envía el Excel completo.

### Configurar la API Key

Configura un archivo `.env` local (puedes partir de `.env.example`) y agrega tu clave de Google AI Studio:

```env
GEMINI_API_KEY=tu_clave_de_google
```

El modelo configurado por defecto es `gemini-3.5-flash-lite`. En despliegues de Streamlit Cloud,
configura `GEMINI_API_KEY` en **App settings → Secrets**. También puedes introducir la clave
desde Configuraciones para validarla durante la sesión actual. No subas `.env` a GitHub; está incluido en `.gitignore`.

La clave se mantiene en el servidor y no se muestra en la interfaz. Las preguntas y el
contexto analítico se envían a la API de Gemini para generar respuestas.


## Conexión a bases de datos

La aplicación incluye una primera capa de conectividad con SQLAlchemy para PostgreSQL,
Microsoft SQL Server, MySQL y Oracle. Configura servidor, puerto, base de datos, usuario
y contraseña desde **Configuraciones → Conexión a base de datos**.

En **Datos lineal** puedes explorar esquemas, tablas y vistas, revisar columnas y tipos,
consultar el total de registros, buscar, ordenar, paginar y enviar una página al núcleo
analítico. El editor SQL acepta únicamente una consulta SELECT/WITH SELECT y limita los
resultados a 5,000 filas por ejecución.

Las vistas y metadatos SQL se reutilizan durante 30 segundos y se pueden invalidar con
**Actualizar metadatos y datos desde la base**; la consulta SQL del editor se ejecuta solo
cuando se solicita. El cargador registra duración de lectura/transformación, tamaño del
DataFrame y memoria residente del proceso (requiere `psutil`). Los Engines permanecen aislados
por sesión y reutilizan el pool de conexiones SQLAlchemy.

Para medir la lectura CSV en distintos tamaños, ejecuta desde esta carpeta:

```bash
python tests/benchmark_lectura.py
```

Medición de referencia ejecutada en Windows con Python 3.14; mediana de tres ejecuciones
por tamaño, lector previo (`engine="python"`) frente al lector actual (`engine="c"`):

| Filas | Antes (s) | Después (s) | Mejora | DataFrame (MiB) | RAM proceso (MiB) |
|---:|---:|---:|---:|---:|---:|
| 20.000 | 0,0277 | 0,0047 | 5,91× | 0,86 | 97,39 |
| 50.000 | 0,0696 | 0,0091 | 7,67× | 2,16 | 104,00 |
| 100.000 | 0,1460 | 0,0160 | 9,12× | 4,33 | 117,22 |
| 250.000 | 0,4093 | 0,0399 | 10,27× | 10,99 | 144,32 |

Son CSV sintéticos estrechos (3 columnas); la RAM indicada es la del proceso completo y
no una medición aislada del lector. No se midieron motores PostgreSQL/MySQL reales porque
esta validación no dispone de sus conexiones; la capa SQL se comprobó con SQLite y pruebas.

Dependencias de conexión:
- PostgreSQL: `psycopg`
- SQL Server: `pyodbc` y un Microsoft ODBC Driver instalado en el sistema anfitrión
- MySQL: `pymysql`
- Oracle: `oracledb` (modo Thin)

### Medición de rendimiento

Desde la carpeta que contiene `app.py` se pueden repetir las mediciones sintéticas:

```powershell
py tests\benchmark_rendimiento.py --dashboard-only
py tests\benchmark_rendimiento.py --analysis-only
```

La medición completa también compara CSV (100.000 y 500.000 filas) y Excel (20.000 y 100.000).
En Windows/Python 3.14, con datos sintéticos, se midió:

| Operación | Tamaño | Antes | Después | Reducción |
|---|---:|---:|---:|---:|
| CSV · lector Python anterior vs. motor C | 100.000 × 26 | 1,714 s | 0,149 s | 11,5× |
| CSV · lector Python anterior vs. motor C | 500.000 × 26 | 8,596 s | 0,546 s | 15,7× |
| Excel · `openpyxl` vs. `calamine` | 20.000 × 26 | 5,432 s | 0,923 s | 5,9× |
| Excel · `openpyxl` vs. `calamine` | 100.000 × 26 | 25,636 s | 3,775 s | 6,8× |
| Firma de Proyectado · hash completo vs. identidad/estructura | 100.000 × 44 | 0,116034 s | 0,000348 s | 333× |
| Clasificación ABC · copia completa vs. columnas requeridas | 100.000 × 44 | 0,295313 s | 0,248952 s | 1,19× |
| Contexto de Arex · sin caché vs. reutilizado | 10.000 × 44 | 0,180921 s | 0,000020 s | 9.046× |
| Dashboard · rerun idéntico (Resumen) | 500.000 × 26 | 1 llamada a stock por rerun | 0 llamadas; 0,126 s | No recalcula el stock |
| Dashboard · rerun idéntico (Presentación) | 500.000 × 26 | 1 llamada a stock por rerun | 0 llamadas; 0,116 s | No recalcula el stock |
| Proyectado · cálculo completo | 100.000 × 44 | No medido antes | 0,508 s | La fórmula no cambió |
| Forecast · producto / agrupación / validación | 100.000 × 12 meses | No medido antes | 0,005 / 0,012 / 0,051 s | Línea base actual |

RSS del proceso lector aislado antes/después: CSV 100k 128,38/125,02 MiB; CSV 500k 265,73/247,92 MiB; Excel 20k 112,23/103,98 MiB; Excel 100k 147,59/133,42 MiB. El `DataFrame` resultante ocupó respectivamente 22,08; 110,42; 4,95 y 24,75 MiB. En el Dashboard AppTest, el `DataFrame` de 500k ocupó 146,72 MiB y el proceso de prueba 540,77–665,37 MiB; este último incluye Streamlit/AppTest y no es una medición aislada de producción. En el benchmark estadístico, el `DataFrame` de Proyectado ocupó 37,44 MiB y el proceso 269,89 MiB; el de contexto Arex, 3,74 MiB y el proceso 395,81 MiB tras ejecutar las mediciones.

Son tiempos de este equipo y de datos sintéticos; no representan una garantía de latencia en producción. En varias ejecuciones, el primer render de Resumen varió entre 1,58 y 1,99 s y el rerun entre 0,061 y 0,126 s. La caché se invalida al cambiar la referencia de la fuente, mapeos, filtros o ámbito de usuario/empresa. Las fuentes deben publicarse como DataFrames nuevos cuando cambien; no se detecta mutación externa in-place. No se midieron consultas contra PostgreSQL/Supabase reales ni se ejecutó `EXPLAIN ANALYZE` por no disponer de credenciales/conexiones del usuario.

**Seguridad:** utiliza credenciales de base de datos de solo lectura. Las claves no se
deben incluir en el repositorio ni en archivos compartidos. La conexión activa se conserva
en memoria durante la sesión de Streamlit.


## Persistencia de sesión y preferencias

Los datos cargados (DataFrames y resultados de planificación) permanecen en la sesión activa de Streamlit;
no se guardan en archivos compartidos entre usuarios. Las preferencias de usuario y empresa se almacenan
en `public.preferencias_usuario` de Supabase con políticas RLS. Las contraseñas SQL no se persisten y deben
introducirse al crear una conexión. Las cargas Excel/CSV deben volver a realizarse en una sesión nueva.


## Tablas relacionadas

Disponible cuando hay una base de datos conectada (Configuraciones). Elige la conexión y el esquema; hay cuatro vistas:

- **Relaciones**: lista lo que cada tabla referencia (`articulos → proveedores`) y lo que la referencia
  (`articulos ← movimientos`). Las relaciones se leen de las llaves foráneas declaradas. Si la base no las declara
  (ERP, bases antiguas) puedes **crear relaciones manuales** (`ventas.cod_art = articulos.cod`) o aceptar
  **sugerencias** basadas en nombres de columna. Las manuales se guardan en `data/relaciones_manuales.json`, por conexión.
  El explorador de tablas de Datos lineal muestra el mismo panel «Tablas relacionadas» al elegir una tabla.
- **Navegar**: elige una tabla, selecciona una fila y abre sus tablas relacionadas ya filtradas por el valor de la llave
  (artículo → ventas → …). Las migas de pan permiten volver a cualquier nivel.
- **Unir tablas**: elige la tabla base y sus columnas, marca las tablas relacionadas y las columnas que quieres traer.
  La app arma un único `SELECT … JOIN …` con SQLAlchemy Core (nunca concatena texto SQL), muestra una vista previa y el
  SQL generado, y con un clic carga el resultado (hasta 50,000 filas) en Datos lineal → su motor, de donde lo usan el
  Dashboard y Arex. En relaciones de uno a muchos (artículo × ventas) se avisa de que la unión repite filas y se ofrece
  **agregar antes de unir** (suma, promedio, mínimo, máximo o conteo), para tener una fila por artículo.
- **Mapa**: diagrama de las relaciones alrededor de una tabla (directas, hasta 2 saltos o todo el esquema).

Límites actuales: las uniones parten de una tabla base y alcanzan sus relaciones directas (un nivel); las relaciones
manuales se crean entre tablas del mismo esquema.


## Novedades

### Alerta de rotura (junto a las pestañas)
En la misma línea de las pestañas hay un icono de advertencia con el número de artículos en **rotura / sin stock**
(stock ≤ 0 o vacío, la misma regla del indicador «En rotura»). Se actualiza solo al cargar o cambiar datos.
Al pulsarlo se abre una ventana con **código, stock actual, mínimo, máximo y sugerido de compra** (más la
descripción si está asignada), con búsqueda y descarga CSV. Si no hay datos o falta asignar la columna de stock,
el botón lo indica.

### Arex con más capacidades (Gemini, function calling)
* **Agrandar gráficos:** «resalta el gráfico de ventas», «agranda el lead time»… abre una vista ampliada
  (con sus datos) y deja la tarjeta resaltada en el Dashboard hasta la siguiente pregunta.
* **Lectura de toda la aplicación:** el selector de Arex tiene «Todo (visión general)» y «Tablas relacionadas».
  Arex recibe perfil de todas las columnas, indicadores, roturas, datos de cada gráfico, parámetros,
  fuentes cargadas, conexiones y relaciones. Para cifras del conjunto completo ejecuta análisis de solo lectura
  sobre **todos** los registros (`analizar_datos`).
* **Cambios a petición:** puede añadir columnas (p. ej. proyecciones), cambiar parámetros de Configuraciones
  (lead times, factor de seguridad, nivel de servicio, meses de histórico, moneda) y reasignar columnas del
  mapeo. Cada cambio de datos deja un respaldo; el botón ↩️ del chat deshace hasta los últimos 5 cambios.
  Arex solo cambia algo si se lo pides explícitamente.

El código que escribe el modelo corre en un entorno restringido (sin imports, archivos, red ni atributos
privados; sin `while`). Es una protección razonable para uso local, no un aislamiento de seguridad completo.

Archivos nuevos: `ui/alertas.py`, `ui/catalogo_graficos.py` (los gráficos del Dashboard ahora se definen aquí y
se reutilizan en la vista ampliada), `core/arex_herramientas.py`.


## Monitor comercial En vivo

La pestaña **En vivo** es un módulo adicional y no sustituye el Dashboard ni el motor de compras.
Permite seleccionar una conexión SQL activa (PostgreSQL, SQL Server, MySQL u Oracle) y una tabla/vista,
o cargar un archivo Excel/CSV de ventas. El usuario asigna las columnas de fecha, artículo/código y
cantidad vendida. La consulta SQL se limita a 5,000 filas por actualización y se ejecuta en modo lectura.

El análisis incluye:
- **Tendencias:** comparación del periodo reciente frente al periodo inmediatamente anterior.
- **Baja rotación:** artículos con menor frecuencia de movimientos dentro del conjunto observado.
- **Picos:** anomalías diarias comparadas con la media y desviación estándar del artículo.
- **Zona de compra:** demanda objetivo por días de cobertura. El cálculo de cantidad sugerida requiere
  vincular una fuente de inventario; sin ella, no se afirma que exista una necesidad real de compra.

La vista SQL se refresca cada 30 segundos mientras está activa. Arex interpreta una nueva firma de
picos y crea una alerta dentro de la aplicación; si Gemini no está configurado, se conserva una alerta
determinística. No se envían correos, no se ejecutan compras y no se modifican registros externos.
La detección estadística requiere histórico suficiente: los resultados dependen de la calidad, granularidad
y rango temporal de la fuente seleccionada.


## Dashboard reorganizado

El Dashboard se organiza en las categorías Resumen, Ventas, Inventario, Compras, Proveedores y Finanzas. Cada categoría incluye una acción para solicitar a Arex una explicación de los indicadores y gráficos. Se incorporó un análisis de baja rotación basado en las columnas de ventas históricas disponibles (Venta M-n). La detección de picos en tiempo real permanece en En vivo y requiere registros transaccionales fechados para un análisis estadístico fiable.

### Presentación ejecutiva PDF

En **Dashboard → Presentación**, usa **EXPORTAR PRESENTACIÓN PDF** para configurar compañía, proyecto, objetivo y nivel de detalle. El informe captura las visualizaciones y tablas que AREX ya presenta, respeta filtros y empresa activa, y genera una sola solicitud agrupada a Gemini usando la configuración existente de Arex. Si Gemini no está configurado o falla, el documento conserva las métricas y visualizaciones e informa que no hubo interpretación automática.

Los niveles **Ejecutiva**, **Analítica** y **Detallada** controlan cuántos gráficos y filas de tablas se incluyen. El PDF se genera en memoria y se reutiliza en la sesión cuando no cambian datos exportables, filtros, objetivo, profundidad ni empresa. Instala `reportlab` para el PDF y `vl-convert-python` para exportar las figuras Altair como imágenes; ambos paquetes están en `requirements.txt`.

Benchmark reproducible sin Gemini ni acceso a bases de datos: `python tests/benchmark_reporte_ejecutivo.py`. En el entorno de desarrollo, 6 categorías y 12 gráficos generaron un PDF de 0,04 MiB en 3,45 s (preparación 0,016 s, gráficos 2,653 s, PDF 0,780 s); pico medido por `tracemalloc`: 11,02 MiB, con aumento de RSS de 100,21 MiB durante la inicialización de `vl-convert-python`. No existe una medición «antes», porque la generación PDF no estaba implementada.

## Pestaña Proyectado · motor de sugeridos

La pestaña **Proyectado**, ubicada inmediatamente a la derecha de **En vivo**, permite calcular sugeridos a partir de los datos activos, un Excel/CSV independiente o una tabla de una conexión SQL configurada.

### Parámetros disponibles

En **Configuraciones → Parámetros de análisis** se pueden activar la agrupación por código, efectividad de ventas, pendiente de despacho y clasificación ABC; además se establecen mínimo y múltiplo global de compra, meses históricos y nivel de servicio. En Proyectado también se pueden asignar columnas de mínimo y múltiplo específicos por proveedor cuando estén presentes en la fuente.

### Reglas del cálculo

- La agrupación suma stock, tránsito, compras, pendiente y ventas mensuales por código. Los atributos descriptivos y comerciales se conservan desde el primer registro del grupo.
- La efectividad equivale a meses con venta / meses históricos disponibles. Una efectividad inferior al umbral marca el artículo para revisión; no elimina silenciosamente el sugerido.
- La cantidad pendiente de despacho, si está mapeada y activada, se utiliza como saldo de orden abierta en lugar de sumar también Compras abiertas, para evitar contar dos veces el mismo compromiso.
- La demanda durante el lead time incorpora factor de seguridad y una reserva estadística basada en desviación estándar y nivel de servicio.
- Los múltiplos se redondean al más cercano y luego se aplica el mínimo de pedido, sin crear órdenes cuando la necesidad calculada es cero.
- La clasificación ABC se calcula por unidades vendidas o rentabilidad estimada (margen unitario × unidades). Para utilizar la ABC del sistema se debe asignar su columna.
- El resultado incluye estado y comentario explicativo, y puede exportarse a Excel o CSV.

### Fuentes SQL y actualización

La consulta de Proyectado admite límites de 10.000, 50.000, 100.000 o 250.000 filas por ejecución. Los resultados permanecen como una instantánea en la sesión hasta que el usuario pulsa **Actualizar datos de la base**; no hay sondeo automático. Para universos mayores, se recomienda preparar una vista SQL filtrada o agregada para que el cálculo no cargue filas innecesarias en memoria.

### Integración multitabla y relaciones encadenadas

En **Tablas relacionadas → Unir tablas → Unión encadenada automática** puedes seleccionar una tabla principal y una o varias tablas relacionadas, aunque no tengan una relación directa. El sistema busca la ruta más corta mediante las relaciones declaradas, manuales o sugeridas, incorpora las tablas intermedias, permite seleccionar las columnas de cada tabla y genera el `JOIN` con SQLAlchemy.

La vista previa muestra el resultado y el SQL generado. Al cargarlo, el conjunto pasa por el flujo central `aplicar_dataframe`: queda disponible para Dashboard, Arex y Proyectado (opción «Datos cargados»). En En vivo se añade la fuente «Datos cargados / integración» para analizarlo como fuente de movimientos/ventas, siempre que sus columnas correspondan al mapeo de ese análisis. La funcionalidad se ofrece por cada conexión soportada: PostgreSQL, SQL Server, MySQL y Oracle.

**Alcance técnico:** cada consulta encadenada se ejecuta dentro de una misma conexión/base de datos seleccionada. La unión federada entre motores distintos (por ejemplo, unir directamente una tabla MySQL con otra Oracle en una sola consulta) requiere una capa adicional de federación o staging y no se activa con esta ampliación. Las relaciones múltiples y encadenadas dentro de cada conexión sí quedan soportadas.


## Despliegue en Render

1. Crea un servicio **Web Service** conectado al repositorio y define como **Root Directory** la carpeta que contiene `app.py`, `requirements.txt` y `.streamlit/`.
2. Usa `pip install -r requirements.txt` como **Build Command** y `streamlit run streamlit_app.py --server.address 0.0.0.0 --server.port $PORT` como **Start Command** para mantener el despliegue heredado de Streamlit.
3. En las variables secretas del servicio configura `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_REDIRECT_URL` (URL pública de Render) y, si usas Arex con Gemini, `GEMINI_API_KEY`. Nunca incluyas `SUPABASE_SERVICE_ROLE_KEY` en el servicio Streamlit.
4. Aplica previamente las migraciones de Supabase y permite la URL pública en Redirect URLs. Comprueba el registro, correo, login, recuperación y RLS con cuentas de prueba antes de publicar.

Render puede reiniciar el proceso y su disco es efímero por defecto: los archivos cargados, conexiones y DataFrames de AREX viven en la sesión y deben volver a cargarse tras un reinicio o una nueva sesión. No se probó un despliegue real en Render ni se verificaron proveedores de correo o servicios externos.
