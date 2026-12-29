# AREX Analytics · informe de infraestructura y operación

16 de diciembre de 2026 · base Git d738a7e · Solo validación local. No se publicó código, no se conectaron dominios ni se contrataron servicios. **No autorizar datos empresariales reales hasta verificar aislamiento, recuperación y carga.**

## Auditoría y decisiones

- La raíz Git es `analizador_compra`. El repositorio contiene la aplicación histórica Streamlit (`streamlit_app.py`, `ui`, `auth`, `static`, `assets`), un cliente alternativo en `frontend/src`, el cliente activo `frontend/native`, API y servicios en `backend`, lógica Python en `core`, `config` y `database`, funciones y migraciones en `supabase`, pruebas, ejemplos, documentos y directorios locales. Se excluyen copias anidadas, ejemplos y artefactos privados.
- `app.py` reexporta `backend.main:app`. FastAPI sirve los módulos y monta el cliente nativo al final. El health es de proceso, no de dependencias externas. No encontré rutas absolutas de Windows necesarias en la aplicación servida. Se conservó el desarrollo en 8010.
- Python local 3.14.10. Producción usa Python oficial 3.12.16 slim Bookworm AMD64 con ruedas binarias. `backend/requirements.txt` cubre FastAPI, Uvicorn, multipart, dotenv, HTTPX, Google GenAI, Supabase, SQLAlchemy, pandas, Altair, Excel, PDF, Vega y controladores SQL. `infra/requirements.txt` añade NumPy, statsmodels del entorno histórico, sqlglot y psutil. El forecasting activo usa NumPy y pandas. `infra/constraints.txt` fija 86 paquetes del build Linux probado. Actualizarlo junto con las pruebas al cambiar las dependencias. Se excluyen Streamlit, el editor y el cliente React. No se requiere Node dentro de la imagen.
- Supabase Auth valida el token mediante `auth.get_user`. Hay ocho declaraciones de políticas en las migraciones revisadas y funciones de membresía. El estado del proyecto remoto y su RLS efectivo quedan sin verificar. Las rutas de fuentes temporales comprueban propietario y ámbito activo. La cabecera X-AREX-Company selecciona la empresa y Supabase valida la membresía al acceder a las fuentes. Sin empresa solo se puede acceder a fuentes personales.
- El navegador conserva sesión de Supabase, preferencias y referencias de empresa, dataset y análisis en almacenamiento local o de pestaña. En el servidor se pierden al reiniciar los DataFrames, historial de edición, proyecciones, integraciones, motores SQL, preferencias y claves temporales de IA, propuestas, auditoría en memoria y contadores. El almacenamiento SQLite del Durable Object no persiste estos objetos Python. XLSX usa temporales, CSV y el chat usan streaming.
- Datos Lineal admite 96 MiB por fuente, 768 MiB compartidos, 24 fuentes globales y 4 por usuario entre empresas; además aplica 384 MiB por usuario y 512 MiB por empresa. Proyectado admite 384 MiB de resultados y las integraciones 512 MiB, ambos con caducidad de 15 minutos. Proyectado e Integración mantienen sus límites de 8 entradas y 2 por usuario. Las copias, uniones, Excel comprimido, forecasting y PDF elevan el pico sobre esos valores. La vista previa de Datos Lineal limita a dos análisis simultáneos. El contenedor limita las solicitudes simultáneas de la API a AREX_CONCURRENCY (16 por defecto), incluidos los streams SSE. Al agotarse el cupo devuelve 503. Los archivos del frontend y la comprobación de salud quedan fuera de ese cupo. Uvicorn admite 128 conexiones adicionales para absorber descargas paralelas y conexiones persistentes. El HTML incorpora la configuración pública validada de Supabase antes de cargar los módulos y conserva /config.js por compatibilidad. El chat limita 10 solicitudes por minuto y usuario en memoria.
- SQLAlchemy admite PostgreSQL, MySQL, Oracle y SQL Server. Tablas relacionadas exige lista permitida, pool de 1 más 1 adicional y espera de 10 s por motor. Los cuatro módulos Python importaron en Linux. Se instaló libodbc2. **SQL Server requiere Microsoft ODBC Driver 18**, ausente en la imagen. Su instalación implica revisar y aceptar licencia. No se probó conexión real con estos motores ni se abrió acceso a redes privadas.
- El análisis de patrones del árbol versionado y de los 153 archivos en /app no encontró claves privadas reconocibles. El config.js local versionado ya contiene URL y clave publicable, más una redirección a 8010. Se excluyó de Docker. No se certifican el historial Git, secretos arbitrarios ni el panel remoto. No copiar claves privadas a variables públicas.

## Archivos y comportamiento

| Archivo | Responsabilidad |
|---|---|
| Dockerfile, .dockerignore | Lista de inclusión de código y recursos, sin .env, config.js de raíz nativa, Git, IDE, datos, pruebas ni secretos. Usuario 10001, puerto 8080, un proceso sin reload, comprobación HTTP cada 30 s. |
| infra/start.py | Arranca Uvicorn con backend.main:app. Publica /config.js en memoria antes del montaje estático. Solo acepta URL HTTPS y clave publicable o JWT anon. Usa la redirección al origen que ya admite auth.js. No habilita logs de acceso; registra únicamente métricas agregadas de fuentes temporales (cantidad, bytes, operaciones activas y liberaciones), sin IDs ni nombres de archivo. |
| infra/requirements.txt, infra/constraints.txt | Dependencias y versiones de Linux. |
| wrangler.jsonc, infra/worker.js | Worker, Durable Object, imagen, inicio bajo demanda, espera de salud hasta 60 s, apagado tras 30 minutos de inactividad y un único ID autorizado. |
| infra/proxy.js | Lista de variables permitidas, transferencia directa del cuerpo HTTP sin consumir SSE, protección del puerto interno, respuestas privadas sin caché y registro solo de estado y milisegundos hasta cabeceras. No reintenta solicitudes de negocio. |
| package.json, package-lock.json, .gitignore | Wrangler 4.174.0 aislado del frontend, scripts y exclusión de archivos locales. |
| infra/local.js, infra/local.jsonc | Adaptador exclusivo de Windows para Docker iniciado en 127.0.0.1. No desplegar este archivo de configuración. |
| infra/proxy.test.mjs, infra/smoke.mjs | Pruebas del proxy y comprobaciones HTTP en loopback. |

La [política de programación de Cloudflare](https://developers.cloudflare.com/containers/configuration/scheduling-policy/) marca la opción predeterminada como obsoleta. Se eligió `durable_object` en beta. No admite `max_instances`. El Worker siempre usa `arex-singleton`, el objeto rechaza otros IDs antes de iniciar y solicita `standard-2` en el arranque. La cota es de aplicación y no una cuota global de la cuenta. Cambiar una cuota no distribuye tráfico. La [API del contenedor](https://developers.cloudflare.com/containers/api/durable-object-container/) requiere gestionar el arranque. Para actualizar imagen o secretos, drenar la instancia y confirmar su parada antes de validar la nueva versión. El proceso activo conserva su entorno.

## PowerShell local

Docker Desktop ya está instalado. En otro Windows compatible seguir la [instalación oficial](https://docs.docker.com/desktop/setup/install/windows-install/), habilitar virtualización y WSL 2, reiniciar si se solicita y elegir contenedores Linux. Revisar condiciones de licencia antes de aceptar. Comandos opcionales en una consola con permisos para instalar:

```powershell
wsl.exe --install
wsl.exe --update
winget.exe install --exact --id Docker.DockerDesktop
winget.exe install --exact --id OpenJS.NodeJS.LTS
```

Desde la raíz del repositorio, con Docker Desktop abierto y Node 24 disponible:

```powershell
Set-Location -LiteralPath 'C:\Users\almac\PycharmProjects\WelcomeScreen\Analizador_Compra_Arex_Relaciones_Multiples_PostgreSQL_corregido\analizador_compra'
docker desktop start
docker version
node --version
npm.cmd ci
$env:WRANGLER_SEND_METRICS='false'
docker build --platform linux/amd64 -t arex:local .
npm.cmd run validate
```

Para desarrollo existente, si se desea, ejecutar por separado `py -m uvicorn app:app --host 127.0.0.1 --port 8010`. Para Docker, preparar un archivo local ignorado con solo las variables necesarias. Estos comandos extraen las dos líneas públicas del .env de este equipo sin imprimirlas y preservan cualquier archivo ya preparado. Usar valores sin comillas en el formato de Docker.

```powershell
if (!(Test-Path .env.docker)) {
    Get-Content .env | Where-Object { $_ -match '^SUPABASE_(URL|ANON_KEY)=' } | Set-Content -Encoding ascii .env.docker
}
docker run -d --name arex-local --cpus 1 --memory 6g --env-file .env.docker -p 127.0.0.1:18080:8080 arex:local
node infra/smoke.mjs http://127.0.0.1:18080
docker stats --no-stream arex-local
docker restart arex-local
node infra/smoke.mjs http://127.0.0.1:18080
npm.cmd run dev:windows
```

En otra consola de la misma carpeta ejecutar `node infra/smoke.mjs` y abrir http://127.0.0.1:8787/. El adaptador usa un Durable Object local y sustituye el runtime de Containers por Docker en 18080. El estado del emulador se guarda en %TEMP% para evitar errores de rutas largas. Detener Wrangler con Ctrl+C. Para detener y quitar únicamente la instancia de prueba usar `docker stop arex-local` y después `docker rm arex-local`. Esto descarta el estado temporal.

En Linux o WSL con Node Linux y Docker integrado, instalar las dependencias con `npm ci` en una copia Linux y usar `npm run dev`. Wrangler no soportó Containers nativos en Windows. La distribución Ubuntu local carecía de Node Linux e integración con Docker. No se alteraron estos ajustes.

Repetición de pruebas de backend desde la raíz:

```powershell
py -m pytest backend/tests -q --disable-warnings --tb=no -p no:cacheprovider
docker run --rm --name arex-test-suite --cpus 1 --memory 6g --mount "type=bind,source=$PWD\backend\tests,target=/app/backend/tests,readonly" --mount "type=bind,source=$PWD\app.py,target=/app/app.py,readonly" arex:local sh -c "python -m pip install -q --user pytest && python -m pytest backend/tests -p no:cacheprovider -q --disable-warnings --tb=short && cat /sys/fs/cgroup/memory.peak /sys/fs/cgroup/cpu.stat"
```

## Entorno y panel de pruebas

1. Comprobar la cuenta correcta en Workers & Pages y el subdominio asignado. [Containers requiere Workers Paid](https://developers.cloudflare.com/containers/). Si hace falta contratar o activar algo, detenerse. Evitar una segunda aplicación manual o despliegues automáticos desde GitHub.
2. El panel de arex-analytics-test administra AREX_CONCURRENCY, SUPABASE_URL, SUPABASE_ANON_KEY y, para persistencia de AREX, el secreto AREX_AGENT_DATABASE_URL más AREX_AGENT_REQUIRE_DATABASE=1. [keep_vars](https://developers.cloudflare.com/workers/wrangler/configuration/) conserva las variables del panel en futuros despliegues. Mantener los valores fuera de vars y de los argumentos de despliegue; no cargar archivos .env. El Worker reenvía solo los nombres incluidos en infra/proxy.js al contenedor. Tras cambiar secretos o variables, el contenedor activo no recibe cambios hasta su siguiente arranque: coordinarlo en pruebas; no reiniciar producción sin autorización.
   
   ```powershell
   .\node_modules\.bin\wrangler.cmd login
   .\node_modules\.bin\wrangler.cmd whoami
   npm.cmd run deploy
   ```
3. Verificar en Workers & Pages → arex-analytics-test → Settings → Domains & Routes únicamente `https://arex-analytics-test.<subdominio>.workers.dev`, sin preview URLs ni dominios personalizados. Es una URL pública. En Settings → Variables and Secrets confirmar los nombres SUPABASE_URL, SUPABASE_ANON_KEY, AREX_CONCURRENCY, AREX_AGENT_DATABASE_URL y AREX_AGENT_REQUIRE_DATABASE, sin imprimir valores. En Bindings verificar AREX → ArexContainer. En Containers verificar la imagen arex y la instancia standard-2 al recibir tráfico. Configuración gestionada por Wrangler, sin R2, KV, colas ni rutas DNS.
4. En Observability comprobar logs del Worker sin invocaciones automáticas ni trazas, logs del contenedor apagados. Comprobar metadatos reales del proveedor con pruebas sintéticas antes de admitir datos sensibles. No enviar URLs, JWT, consultas, audio ni cuerpos a herramientas de diagnóstico. Revisar 401, 429, 5xx, reinicios, tiempos, CPU y memoria.
5. En Supabase → Authentication → URL Configuration del proyecto de pruebas añadir Redirect URLs exactas `http://127.0.0.1:8010/`, `http://127.0.0.1:18080/`, `http://127.0.0.1:8787/` y, cuando exista, la URL HTTPS de pruebas terminada en /. Establecer Site URL de ese proyecto de pruebas en su URL HTTPS. No sobrescribir la Site URL de un proyecto compartido. Revisar plantillas, alta, confirmación, recuperación y proveedores según la [guía de redirecciones](https://supabase.com/docs/guides/auth/redirect-urls). Tras aprobar producción, configurar por separado app.arexanalytics.com y su redirección HTTPS. Reservar arexanalytics.com para la web comercial.

| Variables | Uso |
|---|---|
| SUPABASE_URL, SUPABASE_ANON_KEY | Obligatorias. Usar URL del proyecto y clave publicable o anon. Se entregan al navegador. No usar service_role ni sb_secret. |
| AREX_AGENT_DATABASE_URL | Secreto opcional para AREX Agent y Consolidación persistente. DSN PostgreSQL TLS con login de mínimo privilegio y permiso para SET ROLE arex_agent_runtime. No se entrega al navegador; el Worker lo reenvía al contenedor. |
| AREX_AGENT_REQUIRE_DATABASE | Opcional; configurar como `1` al activar persistencia para que un DSN faltante cause error explícito y no se informe una lista vacía. |
| IA por usuario (BYOK) | El Worker excluye claves globales de proveedores. No configurarlas tampoco en Docker local. Las claves temporales se asocian al usuario y proveedor en memoria. Una misma cuenta reutiliza la clave entre sus empresas autorizadas. No existe separación por empresa para esa cuenta. |
| AREX_DB_ENDPOINT_ALLOWLIST | Opcional, pares host:puerto separados por coma. Vacía impide nuevas conexiones SQL externas. |
| AREX_GEMINI_MODEL, AREX_OPENAI_MODEL, AREX_CLAUDE_MODEL, AREX_OPENAI_TRANSCRIPTION_MODEL | Opcionales. Omitir para conservar los modelos actuales. |
| AREX_DATA_CACHE_MIB | 768 MiB en total para DataFrames, originales y copias de deshacer. Máximo configurable 1536. |
| AREX_DATASET_MIB | 96 MiB por fuente en RAM. Máximo configurable 192. El archivo subido sigue limitado a 20 MiB. |
| AREX_DATA_USER_MIB | 384 MiB por usuario, sumando sus empresas. Máximo configurable 1536 y acotado por el presupuesto compartido. |
| AREX_DATA_COMPANY_MIB | 512 MiB por empresa, sumando usuarios autorizados. Máximo configurable 1536 y acotado por el presupuesto compartido. |
| AREX_DATASETS_TOTAL | 24 por proceso, máximo configurable 128. |
| AREX_DATASETS_PER_USER | 4 por usuario, máximo configurable 16. |
| AREX_DATA_IDLE_MINUTES | TTL deslizante de 30 minutos sin actividad, máximo configurable 1440. |
| AREX_CONCURRENCY | 16 en el panel, también valor predeterminado de Docker. Admite un entero positivo en texto o como número JSON. Verificar límites con carga. |
| OPENBLAS_NUM_THREADS, OMP_NUM_THREADS, MKL_NUM_THREADS, NUMEXPR_NUM_THREADS | 1 cada una inicialmente. |
| AREX_CORS_ORIGINS, SUPABASE_REDIRECT_URL | No reenviadas por Worker. Mismo origen, sin CORS abierto. La interfaz calcula el retorno al origen activo. |

Ver [inicio rápido](https://developers.cloudflare.com/containers/get-started/), [Wrangler](https://developers.cloudflare.com/containers/configuration/wrangler/) y [secretos](https://developers.cloudflare.com/workers/configuration/secrets/). En Docker los administradores locales pueden inspeccionar el entorno. Limitar acceso al daemon y a los archivos locales.

## Evidencia y límites

| Comprobación | Resultado local |
|---|---|
| Backend, ejecución histórica | 149 pruebas aprobadas en Windows y Linux, 7 advertencias por ejecución. Linux final 23,78 s. Incluyeron Excel, dashboard, KPIs, forecasting, proyectado, exportación CSV/XLSX, informes, autenticación negativa y aislamiento con dobles de prueba. |
| Backend, auditoría de fuentes | 167 pruebas aprobadas en Windows, 7 advertencias, 22,86 s. No se repitió esta suite en Linux ni contra Cloudflare. |
| Imagen | Linux AMD64, usuario 10001, 1.074.392.798 bytes según inspect, pip check sin conflictos. |
| Wrangler | 3 pruebas Node aprobadas, validación dry-run con build correcto, sin subir. |
| Docker y Worker Windows | Health, HTML, CSS, JS, favicon y config.js 200. SSE sin token 401, origen externo sin permiso CORS. Cache-Control privado en el Worker. Reinicio y repetición correctos. Un intento directo a los 7 s durante carga falló por arranque incompleto. El smoke espera salud antes de comprobar rutas. |
| Recorrido sintético | Contenedor efímero sin credenciales reales con identidad y proveedor simulados. Excel de dos SKU a través del Worker, KPI 12, borrado 204. SSE real por HTTP con eventos a 0,069 y 1,538 s más cierre. El doble de prueba no forma parte de la imagen. |
| Supabase | Desde Docker, Auth settings 200 con clave pública y user 401 sin token. No hubo login positivo, correo, lectura de datos de clientes ni verificación remota de RLS. |
| Recursos | [standard-2](https://developers.cloudflare.com/containers/platform-details/limits/) ofrece 1 vCPU, 6 GiB RAM y 12 GB disco. Docker limitado a 1 CPU y 6 GiB. Tras reinicio 123,1 MiB y 0,19 % CPU en reposo. Contenedor de pruebas con instalación de pytest incluida, pico 255,9 MiB y 28,79 segundos de CPU acumulada. No son cifras de capacidad multiusuario. |

## Revisión posterior de variables y BYOK

Se probó el arranque del Worker con un runtime simulado y la clave publicable con el SDK de Supabase mediante transporte HTTP simulado. Las pruebas de chat sustituyen la identidad, el RPC de membresía y el proveedor. Una cuenta sin clave recibió 503 y una con clave recibió 403 al solicitar una empresa ajena. La misma cuenta usó su clave en dos empresas permitidas. Eliminarla afecta a esa cuenta en todas sus empresas. Si se requiere separación por empresa, hará falta cambiar el alcance de la configuración, selección, uso y borrado de claves previa autorización.

Repetir con Node 24 mediante `npm.cmd run validate` y con Python mediante `py -m pytest infra/test_cloudflare.py backend/tests -q --tb=short`. La validación local no consulta los valores del panel ni certifica la configuración remota.

## Fuentes temporales en Datos Lineal

### Diagnóstico y reproducción local del 16 de diciembre de 2026

El mensaje «Se alcanzó el límite de fuentes en memoria…» aparece en `8dda6d7`. En esa revisión el mismo 503 cubría dos fuentes por usuario, ocho por proceso o 256 MiB compartidos. El cliente solicitaba la nueva fuente antes de borrar la anterior y silenciaba fallos de DELETE. El servidor conservaba fuentes aunque una pestaña nueva careciera de referencia local. La revisión `c126c81` eliminó ese mensaje. El historial por sí solo no identifica la imagen desplegada.

Con el Excel de 4.222.782 bytes, 20.000 filas y 32 columnas, se cargó el DataFrame en el almacén histórico con dos copias independientes del mismo usuario. La tercera creación devolvió el mensaje exacto con 27.465.380 bytes registrados. El rechazo fue por cantidad. La medición anterior de 13.292.690 bytes por fuente difiere de los 13.732.690 medidos en esta ejecución. Ambas están por debajo de 96 MiB.

En Windows con TestClient y en la imagen Docker Linux con Uvicorn, 1 CPU, 6 GiB y red externa deshabilitada, se enviaron seis POST a `/api/v1/data/preview` con el Excel real. Hubo una carga inicial, un reintento con el mismo import_id y cuatro sustituciones. Los seis devolvieron 200, el reintento conservó el ID y cada consulta contabilizó una fuente. DELETE dejó cero fuentes y cero bytes. La identidad y la membresía se simularon. Estas pruebas excluyen el tráfico real, la autenticación remota y la configuración del panel.

### Cómo verificar el despliegue

1. Confirmar el origen afectado en la pestaña Red del navegador. El repositorio configura `arex-analytics-test`. Un push a GitHub o un dry-run de Wrangler no demuestra que haya cambiado la instancia activa.
2. En el origen del incidente, comprobar la respuesta 200 de `GET /api/v1/health`. La versión de este cambio emite `X-AREX-Worker-Protocol: import-v2` desde el Worker y `X-AREX-Data-Protocol: import-v2` desde FastAPI. Si solo aparece el primero, revisar imagen, contenedor en ejecución y posible filtrado de cabeceras. Verificar también que `/js/modules/data-lineal.js` incluya `import_id`. Una parada del contenedor pierde sesiones temporales. Coordinar el drenaje antes de sustituir la instancia.
3. Con una cuenta de prueba autorizada, anotar los contadores de `GET /api/v1/data/sources` antes y después. Seleccionar archivo, hoja o encabezado no debe enviar POST. Analizar envía uno. Actualizar sin cambios consulta las filas. El servidor reconoce el reintento por usuario, empresa, UUID y huella del contenido y parámetros mientras exista la fuente. Los duplicados simultáneos aún pueden ocupar ambos lectores durante el procesamiento. Las cuotas y el registro son locales al proceso.
4. Limpiar envía DELETE por ID con `Prefer: return=representation`. Comprobar `deleted`, `absent` o 202 `pending`. En este último caso confirmar que los bytes pendientes desaparezcan tras terminar la operación. El 204 se conserva para clientes antiguos. El cierre de sesión usa el borrado global del usuario y no debe emplearse para limpiar una sola fuente.
5. Si hay 503, registrar hora, versión, estado, detalle y métricas agregadas. Distinguir rechazo de lectores ocupados de los eventos `rejected_user_count`, `rejected_user_memory`, `rejected_company_memory`, `rejected_total_count` y `rejected_total_memory`. Los logs del contenedor están deshabilitados en el manifiesto actual. No guardar tokens, contenido de archivos ni cabeceras de autenticación.

### Límites y limpieza

Las siete variables de fuentes son opcionales y aceptan enteros positivos; un valor fuera de rango usa el predeterminado. El backend mide memoria con `DataFrame.memory_usage(index=True, deep=True)` para la carga y los snapshots, no el RSS total. Las consultas renuevan el TTL; listar fuentes o dejar una pestaña abierta no. La limpieza periódica cada minuto cubre Datos Lineal, Proyectado, Integración y motores SQL; también se ejecuta al acceder o crear. En presión de cupo, LRU expulsa solo fuentes inactivas. Las operaciones activas y los streams se fijan hasta terminar; un borrado concurrente queda pendiente y las ediciones durante un stream reciben un 409 recuperable. Cerrar sesión borra las fuentes y resultados temporales del usuario, y dispone sus motores SQL tras las consultas activas. Un reinicio del contenedor descarta las fuentes aunque el plazo no haya vencido.

En Datos Lineal, «Limpiar» elimina la fuente actual (o marca su liberación al terminar la operación activa). «Ver mis fuentes en memoria» permite liberar otras cargas del usuario en el ámbito seleccionado, incluidas las de otras pestañas. La lista muestra métricas de bytes y cantidad sin exponer datos de otras cuentas. Exportar antes de limpiar. La primera vez tras la actualización, volver a seleccionar la empresa en Configuraciones si corresponde. Los metadatos de pestaña están separados por cuenta y empresa.

La vista previa acepta dos lecturas simultáneas. Si se envía replace_dataset_id, primero se prepara la nueva fuente y se descuenta la anterior para comprobar capacidad. El cambio se confirma con un ID nuevo bajo bloqueo. Los clientes deben enviar X-AREX-Company en solicitudes sobre fuentes empresariales y el mismo company_id en el formulario de carga. La lista GET /api/v1/data/sources solo devuelve metadatos.

En Docker con 1 CPU y 6 GiB, ocho tablas numéricas sintéticas de 240 000 filas por 48 columnas ocuparon 703,1 MiB. La novena excedía el presupuesto y se rechazó. Un reemplazo con el mismo tamaño funcionó. El pico de memoria del contenedor fue 880 MiB y el proceso quedó en 69,9 MiB RSS tras limpiar. Esta medición aislada no incluye Excel comprimido, texto ni cálculos simultáneos.

## Condiciones antes de escalar

1. **Seguridad primero.** En un proyecto aislado probar dos empresas con usuarios exclusivos, un usuario compartido y otro revocado. Comprobar login, cambio de empresa, roles y denegación de IDs ajenos en lectura, edición, SQL, exportación, chat y operaciones sin company_id. Verificar RLS y RPC contra sesiones reales. Si falla, solicitar autorización para exigir empresa y revalidar membresía en todas las rutas. Probar micrófono, proveedor real, descarga y recuperación en navegador. Revisar exposición de /docs y /openapi.json.
2. **Medir una instancia.** Simular 1, 2, 4 y 8 usuarios con Excel de distintos tamaños, chat y exportaciones simultáneas. Medir RAM máxima, CPU, espera, percentil 95, 503 y reinicios. Ajustar límites de concurrencia y tamaño de página. Probar límites por usuario, empresa e IP antes de abrir tráfico. Definir presupuesto de conexiones para todos los motores y tiempos máximos de consulta. No se configuró un limitador global.
3. **Externalizar bajo autorización.** Supabase para membresía, sesiones analíticas y versiones de resultados. R2 privado sin acceso público, con objetos por empresa y dataset, autorización en servidor, caducidad y URLs firmadas cortas solo cuando proceda. Evitar persistir claves personales en texto plano. Usar caché distribuida segmentada por empresa, usuario, rol, versión y filtros. Preparar trabajos idempotentes de cálculo en segundo plano con cola, límites, cancelación y reintento. Paginar desde la fuente.
4. **Probar recuperación.** Actualmente se debe volver a cargar y recalcular tras el apagado. Simular caída durante carga, cálculo, edición y descarga. Exigir restauración consistente y ausencia de duplicados antes de habilitar varias instancias. Después diseñar enrutamiento por particiones o carga con cuota explícita, drenaje y reversión. No crear servicios adicionales sin autorización.

## Recuperación de fallos de arranque de Containers · 29 de diciembre de 2026

### Causa reproducida

`infra/worker.js` guardaba en el SQLite del Durable Object un marcador `{ image, fallbackImage: null }` si fallaba el primer arranque en frío, porque no había un contenedor anterior en ejecución del cual obtener una imagen de respaldo. En la siguiente solicitud, cuando la imagen configurada seguía teniendo el mismo identificador digest-pinned y el contenedor estaba detenido, `ready()` trataba el marcador como un rollback pendiente y lanzaba `No previous container image is available` en vez de volver a intentar `container.images.arex`. El error de la primera inicialización no se había guardado en el marcador, por lo que la excepción de la línea 51 era secundaria y no permite reconstruir la causa original histórica.

La corrección limpia el marcador sin respaldo y vuelve al flujo normal de inicio de la imagen desplegada. Un rollback se intenta únicamente cuando un fallo de la imagen deseada fue observado y se registró una imagen previa concreta; si el rollback también falla, el Worker registra ambas excepciones y propaga la excepción de la imagen deseada. Los fallos al persistir o limpiar el marcador tampoco reemplazan el error de arranque. Una imagen solo se considera disponible después de `start()` y de que `/api/v1/health` responda correctamente.

La implementación usa la API nativa de Containers disponible en `this.ctx.container`: `images`, `inspect()`, `start()`, `setInactivityTimeout()`, `signal()` y `destroy()`. Wrangler resuelve las imágenes configuradas a referencias fijadas por digest al desplegar; no existe en este flujo una consulta previa al registro de imágenes históricas. La imagen de rollback se conserva únicamente cuando `inspect()` permitió observar un contenedor anterior en ejecución.

### Validación y recuperación segura

- `npm.cmd run validate` valida localmente las pruebas y genera un `wrangler deploy --dry-run`; **no** inicia una instancia remota ni demuestra que la imagen configurada pueda arrancar en Cloudflare.
- En el Worker de pruebas, confirmar primero la cuenta y el nombre `arex-analytics-test`; desplegar mediante el proceso aprobado para pruebas y verificar el arranque frío, `/api/v1/health`, el log de `desired_image_start` si falla y, cuando haya respaldo, el log `rollback_start` con ambas causas. Confirmar que el marcador se elimina tras un arranque saludable.
- Para `arexanalytics.com`, no ejecutar el script de pruebas ni borrar almacenamiento, Durable Objects o contenedores. Confirmar en Cloudflare cuál Worker atiende el dominio y su versión, preparar una versión con esta corrección y desplegarla únicamente mediante el proceso de producción aprobado; luego emitir una solicitud controlada y comprobar `/api/v1/health` y logs del Worker.
- No se inspeccionó ni modificó el Durable Object remoto, no se verificó la disponibilidad real de las imágenes en Cloudflare y no se desplegó ni reinició producción en esta validación local.

### Diagnóstico del startup timeout · 29 de diciembre de 2026

Una solicitud autorizada a `https://arexanalytics.com/api/v1/health` alcanzó el Worker `arex-analytics-test`, versión `9019f5a8`, y produjo una excepción de Durable Object después de aproximadamente 62,6 s. La etapa confirmada por el stack fue `ArexContainer.waitForHealth()` → `startImage()` → `ready()`, con `Startup timeout`; la API no llegó a devolver un estado saludable. Esto confirma el punto de fallo, pero no la causa dentro de la aplicación o del runtime.

La observabilidad del contenedor estaba apagada y `waitForHealth()` descartaba errores de conexión y estados HTTP. Se añadieron campos de diagnóstico restringidos a cantidad de sondeos, duración, último código HTTP y nombre de clase de error; no se registran cuerpo de respuesta, mensaje de excepción, cabeceras ni datos de usuario. Para la captura de runtime se habilitaron temporalmente los logs del contenedor en `wrangler.jsonc`. Cloudflare retiene estos logs por siete días y aplica sus tarifas de observabilidad; desactivar la configuración después detiene la ingestión futura, pero no acorta la retención de lo ya emitido.

El cambio local no soluciona por sí mismo el arranque: primero se necesita desplegarlo en el Worker que atiende producción, capturar el error de inicio, corregir la causa demostrada y volver a verificar salud. La autenticación Wrangler disponible durante esta investigación era de solo lectura y no tenía permiso de despliegue. El `wrangler.jsonc` de este repositorio nombra `arex-analytics-test`; no se debe desplegar desde un árbol de trabajo sucio ni asumir que otro Worker es producción sin verificar destino e imagen.
