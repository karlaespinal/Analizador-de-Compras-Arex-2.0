# AREX · Ejecución de las etapas A, B y C en Supabase

**23 de diciembre de 2026 · Producción · A, B y C confirmadas. Etapa D pendiente.**

[Plan de conciliación](AREX_PLAN_CONCILIACION_SUPABASE.md) · [Manifiesto de las 17 migraciones](../backend/tests/reconciliation_manifest.json)

## Respaldo previo

La CLI de Supabase no enumeró copias físicas disponibles y comunicó PITR inactivo. Con autorización expresa se hizo una copia lógica protegida mediante DPAPI en el perfil local de Windows. La primera verificación detectó cambios en el contenido de la tabla de cuentas antes de escribir en producción. Se detuvo la operación, se renovó la copia, se repitió la restauración y se verificó de nuevo la coincidencia del origen. Se conservaron ambas copias fuera del repositorio.

La referencia que corresponde al estado inmediatamente anterior a la conciliación es la segunda.

- Archivo en `%LOCALAPPDATA%\AREX\Backups\AREX-ABC-20261223T175741Z.zip.dpapi`.
- SHA-256 del archivo cifrado `25132d0f69ae677757f1220d16d78e880b9ca6c7709947e4ad4e5dcb6f60d7ed`.
- Estructura de los esquemas public, arex_agent y auth. Datos de las 13 tablas AREX de partida y de siete tablas de identidad. Se excluyeron sesiones, tokens de renovación, registros de auditoría de Auth y estados transitorios. El respaldo no abarca archivos de Storage ni configuración del proveedor ni secretos de infraestructura.
- Restauración ensayada en PostgreSQL 17 en memoria, sin red, en un contenedor temporal. Coincidieron las huellas de contenido y el recuento de cada una de las 20 tablas, además de las 93 firmas de estructura de partida. Los tres bloques también se ensayaron con esta copia antes de intervenir en el destino real.
- La copia requiere acceso al perfil de Windows de origen. No constituye una copia física del servicio ni un respaldo independiente del equipo. No contiene datos creados después de su generación. Conservar el perfil y planificar una segunda copia recuperable en una ubicación protegida independiente.

Para repetir la comprobación local, usar el mismo usuario de Windows con Docker activo y la imagen local postgres:17. El verificador solo restaura la copia previa a A, B y C en un contenedor efímero y lo elimina al terminar. No conecta a Supabase. No utilizar esta copia para sobrescribir producción.

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python314\python.exe" -I -B "$env:LOCALAPPDATA\AREX\Backups\Verificar-AREX-ABC-20261223T175741Z.py"
```

## Historial, orden y controles

Se comprobó el destino, el manifiesto de scripts y la concordancia de la estructura de partida. Se probó el reconocimiento de versiones en un PostgreSQL sin historial y sin datos reales. En producción se registraron las ocho versiones equivalentes sin repetir sus scripts. Cada bloque posterior se ejecutó en su propia transacción y se registró tras validar su resultado. Se limitaron las esperas por bloqueos y se protegieron las tablas originales de AREX contra escrituras simultáneas durante cada bloque. Las verificaciones previas y posteriores revisaron las huellas de las tablas originales, la estructura, el historial y la ausencia del control de la etapa D.

| Bloque | Versiones reconocidas o ejecutadas | Tablas AREX acumuladas | Firmas acumuladas | Historial acumulado |
|---|---|---:|---:|---:|
| Base reconocida | 20261126000100, 20261126000200, 20261201000100, 20261211000100, 20261217000100, 20261217000200, 20261218000100, 20261222000100 | 13 | 93 | 8 |
| A · Preferencias de apariencia | 20261214000100 | 14 | 99 | 9 |
| B · Datos maestros y ejecución | 20261220000100, 20261220000200 | 24 | 159 | 11 |
| C · Modelos, paneles, compras y predicciones | 20261221000100, 20261221000200, 20261221000300, 20261221000400 | 31 | 203 | 15 |

## Comprobación final de solo lectura

- 31 de 31 tablas de public y arex_agent con RLS activa, incluidas las 23 privadas. Ninguna tabla privada con permisos CRUD directos para los roles anon o authenticated.
- Seis políticas de Consolidación. Cero índices inválidos y cero restricciones pendientes de validación en los dos esquemas.
- Coincidencia exacta de las 203 firmas previstas y de las huellas y recuentos de las 20 tablas respaldadas al finalizar.
- Historial con las 15 versiones previstas. Las dos versiones pendientes son 20261222000200 y 20261223000100. No se creó el esquema arex_privacy ni se activó el control previo. La función de aceptación existente se conservó.
- No se desplegó ninguna aplicación ni se modificó Cloudflare. No se hicieron pruebas funcionales con escrituras de usuarios de producción. La validación cubre estructura, permisos y conservación de datos en el corte comprobado.

**No ejecutar una sincronización general de migraciones mientras D siga pendiente.** La etapa de privacidad requiere una decisión separada tras revisar los clientes y demás consumidores de la API de datos.
