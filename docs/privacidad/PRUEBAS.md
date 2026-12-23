# Verificación local del compromiso 1.0

Fecha de ejecución 22 de diciembre de 2026. Se utilizaron cuentas sintéticas, servicios aislados, archivos del frontend de esta rama y datos de prueba. Se desactivó la carga de credenciales de los archivos de entorno. No se ejecutaron operaciones contra Supabase de producción o Cloudflare.

## Resultados

- **Python**. 798 pruebas y 66 subpruebas aprobadas en la ejecución conjunta, sin fallos. Se registraron 16 advertencias. Las tres pruebas optativas omitidas se ejecutaron por separado en el entorno aislado.
- **PostgreSQL optativo**. Las tres pruebas de Consolidación excluidas de la ejecución general pasaron en el laboratorio con dos empresas ficticias, datos sintéticos y un rol sin privilegios administrativos.
- **JavaScript**. 48 pruebas aprobadas en las suites de interfaz e infraestructura.
- **Laboratorio de privacidad**. Pasaron la aplicación de las migraciones en orden, la validación de JWT de Auth, el control de PostgREST, el aislamiento de empresas y usuarios, la concurrencia y el cambio de contraseña. Los puertos de prueba se publicaron únicamente en loopback. Se retiraron los recursos Docker creados para el ensayo.
- **Interfaz**. Pruebas en Chromium y repetición con perfiles independientes de Chrome y Edge. El segundo navegador usó emulación táctil. Se simularon la sesión del SDK y la API en las pruebas visuales. Se probaron los servicios reales por separado en Docker. No se utilizó un teléfono físico ni un proveedor de correo externo.

| Escenario | Evidencia |
|---|---|
| Primer acceso y rutas directas | El cliente solicitó únicamente privacidad hasta la aceptación. Las 179 operaciones empresariales de OpenAPI devolvieron 403 con el indicador de aceptación pendiente. |
| Casilla, foco, teclado, clic exterior y Escape | Se verificaron foco dentro del diálogo, botón inicialmente deshabilitado, activación por espacio y permanencia del diálogo tras clic exterior, Escape y cambio de ruta. |
| Rechazo y cierre de sesión | El segundo usuario salió a la pantalla de autenticación sin crear un registro. |
| Conexión interrumpida o respuesta incongruente | Se simularon errores de transporte, 503 tanto al consultar como al aceptar y recibo de otra identidad. El cliente ofreció reintento. La API no autorizó el acceso. |
| Duplicados | Diez solicitudes en cinco hilos devolvieron el mismo instante y se comprobó una sola fila. |
| Otro usuario y otra empresa | La segunda identidad no leyó la aceptación ajena. Se rechazaron escritura de identidad o fecha, cambio de versión no habilitada, actualización y borrado. Las empresas visibles fueron diferentes tras la aceptación. |
| Nueva sesión y cambio de contraseña | Supabase Auth local cambió la contraseña. Una autenticación posterior recuperó la misma fecha UTC. |
| Otro navegador o dispositivo, cookies y almacenamiento | Una recarga tras limpiar cookies y almacenamiento, y una sesión independiente de la misma identidad en vista móvil, recuperaron el acceso sin otro aviso. |
| Visualización | Modos oscuro y claro, 1280 × 940, 1200 × 930, 768 × 1024, 390 × 844 y 320 × 568. Se comprobó desplazamiento interno y ausencia de desbordamiento horizontal. |

## Reproducción

Desde la raíz del repositorio, utilizar el entorno Python de desarrollo con las dependencias del proyecto, Playwright y Chromium instalados, Node y Docker local. No cargar credenciales de producción. El laboratorio requiere las imágenes locales `postgres:17`, `public.ecr.aws/supabase/gotrue:v2.199.0` y `public.ecr.aws/supabase/postgrest:v16.8`. El script no realiza descargas. Implementa las funciones auxiliares locales de identidad a partir de las declaraciones del JWT y adapta los prefijos de URL que normalmente resuelve la pasarela de Supabase.

```powershell
$env:PYTHON_DOTENV_DISABLED = '1'
$env:AREX_CONSOLIDATION_INTEGRATION_TESTS = '0'
$env:AREX_TEST_DOCKER = '1'
py -3.14 -B -m pytest -q -p no:cacheprovider backend/tests tests infra --ignore=tests/artifacts
py -3.14 -B -m backend.tests.privacy_local_lab
node --test "frontend/native/tests/*.test.mjs" "infra/*.test.mjs"
```

Los ensayos de red y permisos de producción, el rendimiento bajo carga y la revisión de contratos quedan fuera de este laboratorio.

## Capturas

[Escritorio oscuro](privacidad-oscuro.png) · [Escritorio claro](privacidad-claro.png) · [Tableta](privacidad-tableta.png) · [Móvil](privacidad-movil.png) · [Pantalla estrecha](privacidad-estrecho.png)
