# AREX operativo en Proyectado y Dashboard

## Auditoría de la implementación existente

| Área | Punto de integración auditado | Decisión |
| --- | --- | --- |
| Chat y audio | `frontend/native/js/modules/arex-chat.js`, `sendMessage`, `transcribeVoiceSegment`, `speakVoiceResponse` | Conservar MediaRecorder, síntesis, círculo, minimización y el mismo envío por SSE. |
| FastAPI | `backend/api/routes/arex.py`, chat/stream, voice/transcribe, actions, projected/preview, projected/undo, history | Reutilizar rutas de propuesta y aplicación. Incorporar configuración de capacidades y validación de voz. |
| Proveedor | `backend/services/arex.py`, `arex_agent/{providers,transport,gemini,orchestrator,registry}.py` | Conservar selección, respaldo y llamadas de herramientas. Los esquemas Pydantic y dispatch acotan los argumentos. El modelo no tiene una herramienta para confirmar. |
| Contexto | `context.py`, `selection.py`, `services/agent.js` | Resolver referencias por propietario, empresa, conversación, fuente, resultado y versiones. Conservar criterios en lugar de posiciones de pantalla. |
| Seguridad | `get_current_user`, `company_role`, `verify_projected_company`, `access_data_session`, `snapshot_projected` | Revalidar rol, empresa y versión al aplicar. Las capacidades solo restringen los permisos. |
| Edición | `projected_edits.py`, `changes.py`, `proposals.py`, `projected_sessions.py`, `services/projected-actions.js` | Usar el mismo detalle temporal y su historial para chat y plantillas. Los cambios no escriben en archivos ni tablas de origen. |
| Cálculo | `core/proyectado.py`, `recalcular_detalle`, `ajustar_lote_pedido` | Mantener fórmulas. Los cambios de insumos pueden afectar clasificaciones globales y requieren recalcular el detalle. |
| Dashboard | `analytics.py`, `services/dashboard.py`, `services/forecasting.py`, `modules/dashboard.js` | Localizar gráficos por clave de la categoría, abrir con requestView y enfocar tras el render. Entregar el resultado estadístico calculado al componente existente. |

## Uso

1. Seleccionar una fuente y calcular Proyectado. En Configuraciones → AREX → Capacidades del agente, la administración de empresa o el titular del ámbito personal puede restringir las operaciones.
2. Pedir «Busca los artículos de Mahle en Proyectado» y luego «Aumenta un 10 % la compra de esos artículos». También se pueden marcar hasta 30 códigos y pedir un cambio sobre «los artículos seleccionados». La selección se reinicia al cambiar la versión. La tarjeta ofrece una muestra, el número de filas, el cambio de unidades y el impacto económico cuando es calculable.
3. Revisar la tarjeta. La confirmación de todos los cambios está activa inicialmente. Al desactivarla, el atajo automático se limita a órdenes escritas literales verificables de observación o compra individual sin variación económica comprobada. Se conservan las confirmaciones para los demás casos.
4. Para una petición sensible originada por voz, leer la frase con el código de la tarjeta y pulsar Confirmar cambios. El servidor comprueba la transcripción asociada a esa propuesta. El código no autentica al hablante. No se guarda audio en el historial.
5. Pedir «Deshaz el último cambio» o usar la tarjeta. Una versión posterior impide sobrescribir el detalle. Una reversión por marca requiere verificar todas las filas en la muestra del último cambio.
6. Pedir «Muéstrame la evolución de ventas» o «Pronostica las ventas del código A-1 a 60 días». El motor usa períodos mensuales aproximados de 30, 60 o 90 días. Los filtros de meses se refieren a las series de ventas disponibles. Forecasting conserva la selección por nivel de su propio motor.

## Datos y límites operativos

- El sugerido conserva el cálculo analítico. Cantidad manual guarda el valor pedido antes de redondeos. Cantidad ajustada contiene la compra final después de las reglas de lote. Sin ajuste se usa el sugerido. Los semáforos originales siguen describiendo el cálculo analítico.
- El resultado inicial de Datos Lineal incluye la fuente agrupada. Se pueden recuperar líneas retiradas individualmente o con filtros sobre el historial del detalle. Las altas manuales admiten campos de entrada y quantity. Los faltantes permanecen vacíos y se advierte sobre los valores por defecto que necesita el cálculo. El usuario puede elegir otra fuente de Datos Lineal compatible. Se rechazan códigos duplicados y grupos equivalentes ya presentes.
- El historial registra muestras de hasta tres filas y la interfaz consulta los últimos 100 eventos del usuario. Las copias para deshacer conservan hasta diez versiones según memoria y vencimiento de sesión. Las propuestas vencen a los diez minutos y solo se consumen una vez.
- Con la conexión privada configurada, Supabase conserva las capacidades y la auditoría. Sin conexión configurada, el modo local usa memoria y se identifica como tal en Configuraciones.
- Los ensayos locales usan datos efímeros, proveedores de prueba, FastAPI TestClient y Chromium. No verifican claves reales, reconocimiento acústico físico, Supabase remoto ni el despliegue Cloudflare.

## Incorporar artículos desde Datos Lineal

En Proyectado → Detalle de artículos, elige **Datos Lineal · Elegir fuente para AREX** o **Cargar fuente adicional**. La carga usa la primera hoja y la primera fila como encabezado. Para otra hoja o encabezado, prepara la fuente en Datos Lineal. La tabla conserva su resultado y el archivo adicional comparte los límites y el vencimiento de fuentes de la sesión.

Pide «Incorpora desde Datos Lineal el código N-12 con una compra de 45 unidades». La herramienta `incorporar_datos_lineal` admite un código o filtros. Una cantidad explícita requiere una sola fila. El modelo no recibe un parámetro para escoger el identificador de fuente. El servidor comprueba propiedad, empresa y versiones tanto al preparar como al confirmar. La vista previa muestra el archivo y su versión.

Se usan las columnas de entrada del resultado, los roles detectados y el cálculo habitual. Los períodos históricos deben ser compatibles. Se rechazan publicaciones, equivalencias incompatibles, filas duplicadas y propuestas de más de 5.000 artículos. Para corregir un conflicto del origen de cálculo, recalcula. Si cambió la fuente adicional, vuelve a seleccionarla y genera una nueva vista previa.

## Persistencia y coordinación

La migración `supabase/migrations/20261217000100_arex_agent.sql` requiere las migraciones multiempresa anteriores. Se ha ensayado en un PostgreSQL desechable con tablas de identidad de prueba. No se ha aplicado al proyecto remoto.

### Activación en un entorno autorizado de pruebas

1. Aplicar la migración en el proyecto de pruebas. Mantener privado el esquema `arex_agent`. Contiene `capabilities`, `events` y `commits`, con RLS y restricciones de unicidad.
2. Provisionar en el gestor de secretos una cuenta PostgreSQL dedicada, sin privilegios de administración ni BYPASSRLS. Concederle únicamente la membresía del rol de ejecución con `GRANT arex_agent_runtime TO nombre_del_login;`. La cuenta debe poder ejecutar SET ROLE. Es una credencial exclusiva de FastAPI que representa al usuario después de autenticarlo. Nunca entregarla al cliente, a usuarios finales ni al editor de fuentes.
3. Definir el secreto de servidor `AREX_AGENT_DATABASE_URL` con la cadena PostgreSQL de esa cuenta en el mismo proyecto de Supabase Auth. Usar TLS y preferir `sslmode=verify-full` con la autoridad certificadora correcta. La clave pública del cliente Supabase no sustituye la conexión PostgreSQL. Definir `AREX_AGENT_REQUIRE_DATABASE=1` para rechazar el funcionamiento en memoria si falta el secreto. Una conexión configurada que falla devuelve un error y no cambia al modo local.
4. En Configuraciones → AREX, comprobar «Persistencia en Supabase». Guardar capacidades usa la revisión leída al abrir el panel. Una edición concurrente devuelve 409. «Mi historial de operaciones» consulta el ámbito activo. Desactivar historial impide nuevas entradas y su lectura desde la interfaz. El registro mínimo de versiones consumidas sigue operativo. La migración no purga automáticamente el historial persistido.
5. Para distribuir sesiones en Cloudflare, configurar `AREX_REPLICAS` entre 1 y 16, dentro de la capacidad contratada, y mantener un proceso Uvicorn por contenedor. El valor predeterminado es 1. Con varias réplicas se exige el secreto de base de datos. El Worker utiliza el identificador del token solo para afinidad. FastAPI siempre autentica el token y comprueba el ámbito. Mantener estable el número de réplicas mientras haya sesiones activas.

Las revisiones de capacidades se serializan por ámbito. La escritura y el deshacer de Proyectado reservan una versión única por usuario, empresa y resultado. El control de versión y el evento de aplicación se confirman en una misma transacción PostgreSQL después de validar el respaldo en memoria y antes de sustituir el DataFrame. El historial y las capacidades se comparten entre réplicas. Los DataFrames, las claves de proveedores, las propuestas pendientes y los respaldos temporales permanecen en su proceso. La afinidad no ofrece recuperación de estas copias tras perder un contenedor. Si se interrumpe el proceso justo después del commit SQL, se conserva el registro y se debe recalcular desde el origen. No hay escritura sobre la fuente por parte de esta incorporación.

## Laboratorio local de Supabase en Windows

El entorno de pruebas del agente se abre en [AREX de pruebas](http://127.0.0.1:8011/#/configuraciones). Tiene usuarios y datos independientes del servidor habitual. La identificación y las credenciales de la cuenta sintética se encuentran en `%LOCALAPPDATA%\AREX\agent-lab-20261217\private\test-user.json`. La conexión del rol limitado está en `agent.env` en esa misma carpeta privada. No copiar estos archivos al repositorio ni al frontend.

La instancia usa Supabase Auth, Kong, PostgREST y PostgreSQL 17 locales. Solo se publican los puertos de bucle local 54321 y 54322. La CLI aplicó las seis migraciones del proyecto a un volumen propio. Los contenedores con sufijo `-initial` están detenidos y no deben iniciarse junto a sus reemplazos. Las claves de IA del entorno habitual no se cargan en el laboratorio.

Para recuperar el entorno después de cerrar Docker o Windows, iniciar Docker Desktop y, desde la raíz del proyecto, ejecutar únicamente los pasos que correspondan si los servicios están detenidos.

```powershell
docker start supabase_db_agent-lab-20261217
docker exec supabase_db_agent-lab-20261217 pg_isready -U postgres
# Cuando PostgreSQL acepte conexiones
docker start supabase_auth_agent-lab-20261217 supabase_rest_agent-lab-20261217 supabase_kong_agent-lab-20261217
py -m infra.agent_lab
```

En otra terminal, `py -m infra.verify_agent_lab` autentica al usuario de ensayo y comprueba la última revisión y la operación guardadas en la prueba. Si se cambiaron los permisos manualmente, la revisión será diferente. La opción `--prepare` escribe una nueva referencia de ensayo, desactiva la eliminación y genera una operación local de 47 unidades. La ejecución sin esa opción solo comprueba los registros. La comprobación incluye la auditoría y las capacidades, no la recuperación de DataFrames temporales.

## Diagnóstico de Configuraciones y ensayos

La aplicación local debe abrirse en el mismo origen que la API actualizada. Verificar que `/openapi.json` incluye GET y PUT en `/api/v1/arex/configuration/capabilities`. Un GET anónimo debe devolver 401. Un 404 indica que ese servidor o proxy no tiene la ruta. Un 403 requiere revisar la sesión y membresía.

Para repetir las pruebas sin apuntar a datos reales, usar un entorno de pruebas sin secretos de producción, la imagen local postgres:17 y Docker. El ensayo PostgreSQL crea y elimina un contenedor con puerto aleatorio ligado a 127.0.0.1.

```powershell
$env:AREX_TEST_DOCKER = '1'
py -m pytest infra/test_agent_postgres.py
py -m pytest backend/tests/test_arex_operations.py tests/test_arex_agent_browser.py tests/test_arex_configuration_status_browser.py
node --test infra/proxy.test.mjs infra/cloudflare.test.mjs
```
