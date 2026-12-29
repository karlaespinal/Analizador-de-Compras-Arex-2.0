# AREX · Compatibilidad de Cloudflare con la etapa D

**23 de diciembre de 2026 · Dictamen de compatibilidad · Producción consultada en modo de solo lectura**

La aplicación nativa servida por Cloudflare es compatible con la etapa D en el flujo probado. El cambio de Supabase sigue **pendiente de autorización**. Un cliente antiguo de Streamlit incluido en el repositorio consulta la API de datos antes de gestionar la aceptación. Si sigue operativo con el mismo proyecto, los usuarios sin recibo no podrán completar el acceso desde ese cliente.

## Evidencia de producción

Se revisaron [el dominio de AREX](https://arexanalytics.com/) y [el Worker registrado](https://arex-analytics-test.alfredoespinal69.workers.dev/) mediante lecturas HTTP públicas sin identidad de usuario. Coincidieron el destino Supabase, el uso de API en el mismo origen y las cabeceras de protocolo `import-v2` del Worker y el contenedor. La portada del dominio ya incorpora la pantalla de privacidad 1.0. Esta revisión actualiza la observación de la ronda P1.

| Control | Resultado en ambos orígenes |
|---|---|
| HTML y archivos publicados | 17 de 17 coinciden con el árbol de desarrollo tras normalizar saltos de línea. Respuestas 200 con `no-store`. |
| Especificación OpenAPI | Igual al documento de FastAPI local, incluidas las 155 rutas y los modelos `Acceptance` y `PrivacyStatus`. |
| Consulta de estado | GET /api/v1/privacy/status devuelve 401 sin sesión, con referencia de solicitud y protección de caché. |
| Acceso empresarial | GET /api/v1/consolidation/projects devuelve 401 sin sesión. |
| Aceptación | El contrato declara POST /api/v1/privacy/accept. La escritura se ejercitó exclusivamente en el laboratorio. |
| Configuración privada | La autorización administrativa local de Wrangler estaba vencida. No se renovó. No se verificaron la imagen de cada réplica, los secretos ni las variables internas. |

Los 17 archivos incluyen la portada, `app.js`, la pantalla y los estilos de privacidad, el cliente HTTP, autenticación, recuperación de contraseña, preferencias, empresa activa, contexto empresarial, configuración, rutas, navegación, estructura de la aplicación, registro de módulos, Consolidación y vista de autenticación. El control se ejecuta en `frontend/native/js/core/app.js` antes de cargar las preferencias y la empresa. `frontend/native/js/services/api-client.js` distingue una aceptación pendiente de otros 403. FastAPI separa las rutas de privacidad de las empresariales en `backend/main.py`. La coincidencia de OpenAPI confirma el contrato público. El código interno de todas las réplicas y las sesiones remotas autenticadas quedan fuera de esta comprobación.

**Supabase.** Las consultas de catálogo devolvieron `transaction_read_only = on`. Se mantienen las 15 versiones de A, B y C, las 203 firmas del [corte C](AREX_PLAN_CONCILIACION_SUPABASE.md), las seis políticas de Consolidación y las 23 tablas privadas con RLS. La tabla de recibos, sus dos políticas, la RPC de aceptación y la función de comprobación de bloqueo están disponibles con los permisos esperados. No se hallaron el esquema `arex_privacy` ni un ajuste no vacío de `pgrst.db_pre_request` en los ámbitos de rol y base revisados. No se verificaron posibles ajustes externos de PostgREST.

**Uso de la API.** La consulta agregada de registros de Supabase con ventana solicitada de 24 horas contabilizó 789 solicitudes a /rest/v1/, incluidas 318 consultas de recibos y dos llamadas a la RPC de aceptación. En otra consulta, 785 mensajes contenían el identificador python-httpx. Son solicitudes, no usuarios ni confirmaciones de éxito. La biblioteca HTTP puede ser compartida por varias aplicaciones. Los conteos no demuestran que Streamlit esté activo o retirado. No se descargaron registros individuales ni se consultaron recibos o datos personales en producción.

## Resultado de las pruebas en desarrollo

Se añadió el modo [--stage-d](../backend/tests/privacy_local_lab.py) y el [ensayo de transición](../backend/tests/privacy_stage_d_lab.py). Las pruebas usaron PostgreSQL 17, GoTrue y PostgREST en contenedores desechables, dos identidades sintéticas y FastAPI local. Se partió del esquema de C y se aplicaron conjuntamente las versiones 20261222000200 y 20261223000100, con PostgREST ya en servicio. Chromium utilizó los archivos nativos locales. Se sustituyó la entrega de la sesión del SDK del navegador por un JWT real del Auth local y se dirigieron las peticiones al servidor de pruebas. Las decisiones de acceso y los recibos se verificaron en los servicios locales.

| Escenario | Resultado |
|---|---|
| Cuenta con recibo anterior al cambio | Conservó el mismo recibo y siguió accediendo a su empresa sin volver a aceptar. |
| Sesión pendiente emitida antes del cambio | PostgREST recargó el control sin reinicio. El acceso a datos y al contexto pasó de 200 a 403. Pudo leer su estado y aceptar. |
| Navegador en Consolidación | Antes de aceptar solo se solicitó el estado. La casilla fue obligatoria. Tras aceptar, preferencias, empresa y proyectos devolvieron 200. Recargar no repitió el registro. |
| Cuenta bloqueada con sesión previa | Perdió acceso al estado y a proyectos. La otra cuenta siguió operativa. |
| Estado temporalmente inaccesible, sesión caducada, cambio de usuario y aviso 403 pendiente | Pruebas complementarias con respuestas simuladas verificaron el bloqueo de acceso, la salida y el reintento. |
| Integración de empresas y PostgreSQL | Tres pruebas aprobadas por separado. Verificadas lectura, escritura, cambio de empresa, revocación y concurrencia. |
| Suites de regresión | 59 pruebas de Python y 13 de Node aprobadas. Una advertencia de obsolescencia de TestClient. |

Para repetir en desarrollo, usar el directorio raíz del proyecto y las imágenes locales del laboratorio.

```powershell
python -B -m backend.tests.privacy_local_lab --stage-d
python -B -m backend.tests.privacy_local_lab --partial
python -B -m pytest -p no:cacheprovider -q backend/tests/test_privacy.py backend/tests/test_privacy_browser.py backend/tests/test_public_entrypoint.py backend/tests/test_recovery_access.py backend/tests/test_company_management.py backend/tests/test_appearance_preferences.py infra/test_cloudflare.py
node --test infra/cloudflare.test.mjs infra/proxy.test.mjs
```

## Riesgo pendiente y condiciones para autorizar D

1. **Resolver el cliente antiguo.** `streamlit_app.py` usa `auth/session.py:133–168` y `auth/companies.py:98`. Las llamadas directas a `arex_usuario_actual_bloqueado` y `obtener_contexto_usuario` devolvieron 403 para una sesión sin recibo bajo D y 200 con recibo. Se probaron esas RPC, no una instalación remota de Streamlit. El Dockerfile del Worker sirve el frontend nativo. Si el cliente antiguo sigue en uso, adaptarlo o retirarlo antes del cambio. Revisar también integraciones que usen directamente la API con identidad autenticada.
2. **Comprobar la ventana de cambio.** Confirmar las versiones de todas las réplicas y de cualquier imagen de retorno, y que no haya otro control previo externo. El Worker puede volver a una imagen anterior si falla la salud de la nueva. Una respuesta de salud correcta por sí sola no acredita la pantalla de aceptación.
3. **Validar el punto de recuperación de C.** La copia verificada para A, B y C precede a esas migraciones. Antes de autorizar D, verificar una copia actual y la conservación de los recibos existentes, sin precargar consentimientos.
4. **Mantener el alcance.** Según la [documentación de Supabase](https://supabase.com/docs/guides/api/securing-your-api), el control previo se aplica a PostgREST. Storage, Realtime y conexiones SQL directas requieren sus propios controles. FastAPI mantiene su verificación de privacidad independiente.
5. **Solo con autorización posterior**, activar ambas versiones en una ventana coordinada, comprobar la recarga y validar cuentas de prueba con y sin recibo. Si un cliente queda bloqueado de forma inesperada, suspender la apertura al tráfico y revisar el fallo sin desactivar RLS.

No se ejecutaron migraciones, aceptaciones, inicios de sesión de usuario, cambios de configuración ni despliegues en producción. Los cambios locales corresponden exclusivamente a pruebas y documentación.
