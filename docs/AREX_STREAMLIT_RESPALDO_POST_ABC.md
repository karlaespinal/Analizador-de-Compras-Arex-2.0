# AREX · Uso de Streamlit y copia después de A, B y C

**23 de diciembre de 2026 · Producción revisada en modo de lectura · Etapa D sin activar**

## Streamlit

**El servidor local de Streamlit sigue apuntando al Supabase de producción. No se confirmó tráfico reciente atribuible a ese proceso.** Mantenerlo en el inventario de clientes hasta decidir si se retira, se aísla en desarrollo o se adapta a la aceptación de privacidad.

- El proceso Python 26208, iniciado el 12 de diciembre a las 15:37:44 de Bolivia, ejecutaba `streamlit_app.py` desde el directorio de este proyecto y escuchaba en el puerto 8501. La URL y la clave pública de su entorno coincidían con la configuración de producción. La redirección local apunta a localhost en el puerto 8501. No se imprimieron claves ni se modificó el proceso.
- Entre las 14:15:05 y las 14:16:05 del 23 de diciembre, las 31 muestras de conexiones del proceso registraron el puerto en escucha, cero clientes TCP establecidos en 8501 y cero conexiones salientes establecidas en 443. Se trata de un muestreo. Pueden existir conexiones breves entre lecturas.
- `config/settings.py:34–36` prioriza la URL del entorno. `database/supabase_client.py:42–51` crea el cliente bajo demanda. `streamlit_app.py:51` llama al control de sesión. `auth/login.py:413` realiza el acceso mediante Python. `auth/session.py:136` y `auth/companies.py:98` consultan directamente la API de datos de Supabase. Por ello puede permanecer a la escucha sin abrir una conexión continua con Supabase.
- En los registros de Supabase, con ventana solicitada de 24 horas, se contaron 1.252 peticiones de autenticación y API de datos. Ninguna mencionaba explícitamente Streamlit ni una redirección local al puerto 8501. Había 1.208 mensajes con python-httpx, biblioteca compartida con el backend. Esos mensajes no identifican al cliente concreto.
- Como comprobación independiente, las cinco sesiones de Auth conservadas que se crearon o actualizaron en los siete días previos tenían marcador de navegador. Cuatro registros históricos tenían marcador de Python y ninguno de estos mostraba creación o actualización desde el inicio del proceso local. Solo se consultaron recuentos agregados. Las sesiones eliminadas, otros despliegues o clientes sin un identificador distintivo no pueden descartarse.
- No se hizo un inicio de sesión de prueba sobre producción. El [ensayo anterior](AREX_COMPATIBILIDAD_CLOUDFLARE_ETAPA_D.md) confirmó que las RPC usadas por Streamlit reciben 403 bajo D sin una aceptación previa. La presencia del proceso antiguo sigue siendo relevante aunque esté inactivo.

## Respaldo recuperable del corte C

Se generó una copia lógica el **23 de diciembre de 2026 a las 18:15:29 UTC** (14:15:29 de Bolivia). Se almacenó fuera del proyecto, sin sobrescribir las copias anteriores. Las huellas y los recuentos de las 39 tablas coincidieron antes y después de la extracción.

| Elemento | Resultado |
|---|---|
| Archivo | `%LOCALAPPDATA%\AREX\Backups\AREX-POST-ABC-20261223T181529Z.zip.dpapi` |
| SHA-256 del archivo cifrado | `edb7950048284218cae351a685c92296edf6dedf3fabf5ddfcc4b05929e6b7d1` |
| Esquemas | public, arex_agent, auth y supabase_migrations |
| Tablas con datos incluidos | Las 31 de AREX, siete de identidad y el historial de migraciones |
| Identidad | users, identities, instances, mfa_factors, mfa_recovery_code_sets, mfa_recovery_codes y webauthn_credentials |
| Restauración | 39 de 39 comparaciones de contenido y recuentos correctas. Coincidieron las 203 firmas del catálogo de AREX. |
| Historial y controles | Las 15 versiones esperadas. RLS en las 31 tablas de aplicación. Sin índices inválidos ni restricciones sin validar en public y arex_agent. |
| Etapa D | Pendientes 20261222000200 y 20261223000100. Sin esquema arex_privacy ni control previo de AREX configurado en los ajustes de base consultados. |

El archivo se cifró con [DPAPI de Windows](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) con ámbito del usuario. Conservar el perfil y el acceso al equipo de origen. Esta copia local no proporciona recuperación independiente ante pérdida del equipo. Antes de depender de ella para un desastre, conviene disponer de una segunda copia cifrada con recuperación independiente y probarla.

El alcance es la recuperación lógica de AREX en el corte C. No incluye datos de sesiones, tokens de renovación, registros de auditoría de Auth ni estados temporales. No contiene la configuración operativa del proveedor ni las credenciales de infraestructura. Storage devolvió cero buckets y cero objetos en el momento de la consulta. El ensayo no sustituye una restauración completa de la plataforma alojada.

## Repetir la verificación local

Se dejó un verificador junto al archivo cifrado. Usa Python, Docker y la imagen local postgres:17, sin conexión a Supabase. En PowerShell, desde el mismo perfil de Windows, ejecutar el siguiente comando.

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python314\python.exe" -I -B "$env:LOCALAPPDATA\AREX\Backups\Verificar-AREX-POST-ABC-20261223T181529Z.py"
```

El verificador comprueba la huella del archivo cifrado, descifra en memoria y valida el esquema y los datos SQL internos. Restaura en un contenedor PostgreSQL 17 sin red ni puertos públicos, con almacenamiento de datos temporal en memoria. Al finalizar elimina exclusivamente el contenedor de prueba. Se comprobó la salida `RESTORE OK` y la retirada de ese contenedor. Para una recuperación operativa habría que restaurar primero en un destino separado y conciliar los cambios posteriores al corte. No se ha restaurado ni modificado la base activa.
