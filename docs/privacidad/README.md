# AREX Analytics · Compromiso de privacidad 1.0

Implementación local del 22 de diciembre de 2026. Las migraciones se probaron en PostgreSQL desechable. Actualización del 22 de diciembre. En producción se ejecutó exclusivamente el primer script SQL autorizado con la CLI, mediante consulta directa. No se registró en el historial de migraciones. Se comprobaron ambas políticas, RLS, los privilegios y cero aceptaciones tras la instalación. El segundo script y la publicación del cliente y FastAPI en Cloudflare siguen pendientes. Para iniciar la aplicación con esta rama, usar un proyecto Supabase local que tenga aplicadas las migraciones. Con una base antigua la verificación fallará y el acceso quedará bloqueado.

## Acceso de cuentas existentes

- En este equipo, http://127.0.0.1:8010 usa el servicio de identidad de producción. La aceptación voluntaria de cada titular se guarda en ese proyecto.
- http://127.0.0.1:8011 usa el laboratorio independiente. Se reinició para cargar las rutas vigentes. Los registros del laboratorio no se transfieren.
- Al iniciar sesión se comprueba el recibo antes de cargar la empresa. En una pestaña abierta, `frontend/native/js/services/api-client.js` detecta la respuesta 403 con `X-AREX-Privacy: pending`. La aplicación vuelve a comprobar el estado de la sesión vigente. Un rechazo de permisos empresariales ordinario no activa el aviso.
- Estas direcciones de loopback solo funcionan en el equipo que ejecuta los servicios. El sitio público todavía no ofrece la firma. No compartir el servidor de desarrollo ni pedir contraseñas a otros usuarios.

## Decisión de arquitectura

`public.perfiles.usuario_id` identifica a la persona y `public.empresa_usuarios` contiene sus membresías. La nueva tabla enlaza directamente con `auth.users.id`. Cambiar de empresa o contraseña no cambia el sujeto de la aceptación. Un usuario ya existente sin registro recibirá el aviso en su primer acceso tras activar la función. Una cuenta eliminada y recreada tiene una identidad nueva.

La versión del compromiso es independiente de la versión del producto. Los cambios de aplicación, de navegador o de equipo no exigen una nueva aceptación. Una revisión futura del texto que requiera nueva aceptación deberá coordinar la versión del cliente, la del servicio, la política de inserción y el control de la API de datos. Conservar los comprobantes anteriores y archivar el texto aprobado por versión. No reutilizar un identificador para otro contenido.

## Archivos de esta entrega

| Archivo | Función |
|---|---|
| `backend/security.py` | Separa la validación de Supabase Auth de la autorización empresarial. Continúa rechazando sesiones de recuperación. |
| `backend/main.py` | Registra el router de privacidad y exige la autorización en todos los routers empresariales, antes del contexto de datos. |
| `backend/services/privacy.py` | Consulta la versión y el recibo con el JWT del usuario y la clave pública. Verifica identidad, cantidad de filas y fecha con zona horaria. Reutiliza conexiones y evita guardar decisiones entre solicitudes. |
| `backend/api/routes/privacy.py` | Contratos, validación de aceptación explícita y respuestas privadas sin almacenamiento en caché. |
| `frontend/native/js/components/privacy-gate.js` | Componente independiente, contenido, casilla, teclado, solicitud inicial, reintento y salida. |
| `frontend/native/css/components/privacy.css` | Escudo, temas, oscurecimiento, desenfoque, movimiento reducido, foco y desplazamiento. |
| `frontend/native/js/core/app.js` | Verificación antes de preferencias remotas, contexto, navegación y montaje de módulos. Cancela verificaciones obsoletas al cambiar de identidad. |
| `frontend/native/js/services/auth.js` | Permite salir de una sesión pendiente sin llamar a una ruta empresarial de limpieza. |
| `frontend/native/index.html` | Carga de estilos y versión del punto de entrada. |
| [Migración 1](../../supabase/migrations/20261222000100_user_privacy_acceptances.sql) | Tabla, UUID y fecha generados por PostgreSQL, unicidad, privilegios, RLS y función de aceptación idempotente. |
| [Migración 2](../../supabase/migrations/20261222000200_arex_privacy_data_api.sql) | Comprobación previa para solicitudes autenticadas de PostgREST, incluidas las RPC que usan las funciones de administración. |
| `backend/tests/test_privacy.py`, `test_privacy_browser.py` y `privacy_local_lab.py` | Pruebas de FastAPI, interfaz, concurrencia, autenticación y RLS. |
| `backend/tests/test_recovery_access.py` e `infra/test_cloudflare.py` | Ajustes de identidades simuladas para representar la aceptación previa y completar el doble de prueba del contexto de empresa. |
| [Auditoría](AUDITORIA.md), [pruebas](PRUEBAS.md) y capturas en esta carpeta | Hallazgos, límites y evidencia visual. |

Los demás cambios locales de Dashboard, iconos, tarjeta de cuenta y países pertenecen a solicitudes anteriores. Revisar los cambios compartidos en `index.html` y `app.js` al preparar una entrega selectiva.

## Contrato

Ambos endpoints requieren el token Bearer normal de Supabase. El cliente no proporciona identificadores, empresa ni fecha. Una lectura correcta sin comprobante devuelve HTTP 200 y el siguiente objeto.

```json
{"policy_version":"1.0","accepted":false,"accepted_at":null}
```

- `GET /api/v1/privacy/status` consulta al usuario autenticado para la versión en vigor.
- `POST /api/v1/privacy/accept` requiere exactamente `{"policy_version":"1.0","accepted":true}`. Devuelve HTTP 200 con `accepted=true` y el instante UTC original en `accepted_at`. Una repetición conserva la fecha aunque la primera respuesta se haya perdido.
- HTTP 401 indica una identidad ausente o que Auth no pudo validar. Una sesión de recuperación no habilita la API empresarial. HTTP 403 con `X-AREX-Privacy: pending` indica aceptación pendiente en FastAPI. HTTP 409 señala un texto desactualizado. HTTP 422 indica una solicitud inválida. HTTP 503 indica un fallo en la comprobación de persistencia. Ninguno autoriza el acceso.

El cliente realiza una comprobación al iniciar la sesión y conserva solo el resultado en memoria durante esa sesión. Una recarga vuelve a consultar al servidor. No hay comprobaciones periódicas del aviso. FastAPI verifica el recibo en cada petición empresarial y reutiliza la dependencia dentro de la misma solicitud. Esto añade una consulta por petición y una consulta inicial en el navegador. Medir el impacto real en latencia antes de desplegar.

La tabla permite al rol autenticado leer sus propias filas e insertar exclusivamente la columna de versión. La identidad se deriva de `auth.uid()`. El instante procede de `statement_timestamp()` y se normaliza a UTC en la API. Se descartan duplicados con una restricción única y `ON CONFLICT DO NOTHING`. El usuario no puede editar o borrar registros ni asignar identificador o fecha. Una llamada autenticada directa a la función puede registrar la aceptación de su propio titular, igual que el botón. El recibo no certifica lectura efectiva.

## Instalación posterior y comprobaciones

1. Obtener autorización y revisar la [auditoría](AUDITORIA.md). Validar la redacción, la política de conservación y los proveedores con los responsables de AREX. Archivar la versión del texto que se apruebe.
2. Usar primero un proyecto de ensayo con las migraciones previas y un entorno aislado. Comprobar el historial remoto de migraciones y la posibilidad de restaurar la base. Verificar que solo se instalarán los dos scripts previstos. No ejecutar una sincronización que arrastre otras migraciones pendientes.
3. Revisar el rol `authenticator`, los esquemas expuestos y cualquier configuración de `pgrst.db_pre_request` en el rol, base de datos, configuración externa y panel. La segunda migración establece un control para **toda la API de datos autenticada del proyecto**. Solo procede en un proyecto dedicado a AREX. Si ya hay un control, conservarlo y componer ambos en ensayo. El script aborta ante configuraciones no vacías detectadas en el catálogo. No puede detectar todas las configuraciones externas. No exponer el esquema interno `arex_privacy`.
4. Coordinar una ventana sin tráfico empresarial para evitar desfases entre los controles. La primera migración ya se ejecutó directamente en producción. No repetirla. Reconciliar el historial por separado antes de considerar una sincronización automática. Comprobar tabla, privilegios, restricciones, políticas y disponibilidad de la RPC. Verificar el estado pendiente desde una cuenta de prueba.
5. Publicar conjuntamente el backend y los recursos del frontend compatibles. Para Cloudflare preparar la imagen Docker del commit autorizado y comprobar el contenido de la instancia, además del Worker. Drenar la instancia antigua solo con autorización, avisando de la posible pérdida de fuentes en memoria. Mantener el tráfico empresarial cerrado durante la transición.
6. Aplicar `20261222000200_arex_privacy_data_api.sql` y confirmar la recarga de PostgREST y el valor efectivo del control previo. Las excepciones se limitan a la tabla de recibos y la RPC de aceptación. Auth opera fuera de PostgREST. Este control no cubre conexiones SQL independientes, Storage ni Realtime. Revisar aparte otros consumidores, funciones privilegiadas y productos habilitados.
7. Antes de reabrir, validar salud, usuario pendiente, salida, aceptación repetida, consulta posterior, rol de empresa y aislamiento entre dos usuarios. Probar también tablas y RPC directas con JWT ordinarios, incluyendo las rutas administrativas. Revisar tiempos de respuesta y la conducta ante una caída. Volver a abrir el tráfico únicamente tras los controles.
8. Ante un fallo, mantener el acceso empresarial suspendido, conservar la tabla y los recibos y restaurar una versión compatible. Si se requiere revertir el control previo, recuperar la configuración documentada del rol con autorización y recargar PostgREST. No retirar la protección de una vía de acceso mientras esté abierta al público.

No hay nuevas dependencias de ejecución ni credenciales de servicio en el frontend. Las dos migraciones no cambian DNS, Cloudflare ni las políticas de empresas existentes.
