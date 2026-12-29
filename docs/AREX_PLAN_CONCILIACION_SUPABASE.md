# AREX · Plan de conciliación de Supabase

**23 de diciembre de 2026 · Propuesta para aprobación · Sin cambios en producción**

## Decisión solicitada

Autorizar en una ventana posterior, por separado, la actualización de estructura (A, B y C), la conciliación del historial y la activación de privacidad (D). Recomiendo **aplazar D** hasta verificar que todas las versiones activas de los clientes soportan la aceptación y que la API de datos no tiene consumidores incompatibles. La coordinación del despliegue de la aplicación requiere su propia autorización.

La propuesta conserva las 13 tablas de aplicación existentes. Añade una tabla de preferencias y 17 tablas privadas. El objetivo es pasar de 6 a 23 tablas de `arex_agent` y de 13 a 31 tablas AREX en los dos esquemas revisados. Los bloques D y de historial se controlan por separado. Ningún bloque autoriza vaciar tablas, reemplazar datos de negocio, desactivar RLS ni restaurar una copia sobre el proyecto activo.

## Evidencia de partida

- Dos lecturas del catálogo del proyecto vinculado con PostgreSQL 17, CLI de Supabase 3.8.0 y transacción explícitamente de solo lectura. Ambas devolvieron `transaction_read_only = on` y el mismo resultado. Se verificó la coincidencia de la referencia vinculada y la URL de AREX. No se consultaron datos de negocio en producción.
- No se encontró `supabase_migrations` ni su tabla `schema_migrations`. Tampoco existe el esquema `arex_privacy` ni un control `pgrst.db_pre_request` no vacío en los ajustes de rol y base consultados. Esto no verifica la configuración externa de PostgREST.
- Las **93 firmas** de la [consulta de catálogo](../backend/tests/reconciliation_catalog.sql) coincidieron con la reconstrucción local de las ocho versiones de partida. El [corte de referencia](../backend/tests/reconciliation_base.json) contiene metadatos y firmas, sin datos de usuarios. Se comparan grupos de columnas y valores por defecto, restricciones, índices, RLS, políticas, privilegios de tres roles, funciones y disparadores seleccionados. Las firmas permiten detectar diferencias. No certifican cada objeto del proyecto ni la fecha en que se ejecutó un script.
- Las versiones 02 y 04 definen sucesivamente la función de contexto. Las versiones 01 y 08 hacen lo mismo con la administración de membresías. Se contrasta el resultado acumulado. La ausencia de historial impide demostrar la secuencia histórica. No se comprobaron contenidos de roles iniciales, propietarios de objetos, todas las concesiones por columna, políticas externas ni privilegios por defecto del proveedor.

## Inventario y tratamiento

El [manifiesto](../backend/tests/reconciliation_manifest.json) fija el nombre, grupo, tablas y SHA-256 de los 17 archivos normalizando los saltos de línea a LF. Los SQL de migración originales no se editaron. Un archivo nuevo, modificado o ausente invalida este ensayo.

| Orden | Versión | Objeto principal | Tratamiento |
|---|---|---|---|
| 01 | 20261126000100 | Empresas, roles, perfiles, membresías, suscripciones y preferencias | Conservar. Revisar roles iniciales antes de reconocer la base. |
| 02 | 20261126000200 | Contexto de usuario | Conservar la definición final de 04. |
| 03 | 20261201000100 | Administración y bloqueo | Conservar. Requerida por 04, 08 y 17. |
| 04 | 20261211000100 | Contexto con bloqueo | Conservar. |
| 05 | 20261214000100 | Preferencias de apariencia | A. Crear una tabla pública con RLS, distinta de preferencias de usuario. |
| 06 | 20261217000100 | Rol y esquema privado, capacidades, eventos y operaciones | Conservar. Base de 07 y de los módulos privados. |
| 07 | 20261217000200 | Proyectos, fuentes y relaciones | Conservar las tres tablas, permisos, políticas y datos. |
| 08 | 20261218000100 | Membresías de cuentas bloqueadas | Conservar la definición final. |
| 09 | 20261220000100 | Datos maestros | B. Nueve tablas vinculadas a proyectos y usuarios. |
| 10 | 20261220000200 | Ejecución de datos maestros | B. Completar 09, sustituir la restricción de estado recién creada, ajustar permisos y añadir la tabla de huellas. |
| 11 | 20261221000100 | Modelos publicados | C. Cuatro tablas y disparador de limpieza de artefactos sin referencias. |
| 12 | 20261221000200 | Paneles guardados | C. Requiere las versiones de modelo de 11. |
| 13 | 20261221000300 | Planes de compras | C. Requiere 11. |
| 14 | 20261221000400 | Ejecuciones predictivas | C. Requiere 11. |
| 15 | 20261222000100 | Recibos y RPC de privacidad | Conservar. No recrear la tabla ni registrar aceptaciones adicionales. |
| 16 | 20261222000200 | Control previo de PostgREST | D. Requiere 15, cliente compatible y aprobación específica. |
| 17 | 20261223000100 | Sesiones bloqueadas | D. Debe quedar vigente junto con 16 antes de admitir tráfico. |

## Ejecución propuesta después de la aprobación

1. **Preparación.** Identificar el proyecto y la revisión autorizados. Confirmar copia recuperable y punto de recuperación, restauración en un destino separado, responsable de la ventana y del retorno, sesiones activas y estado de integraciones. Ensayar los cuatro grupos sobre esa copia antes del destino real. Verificar permisos por defecto de nuevos objetos, en particular los de `anon`, `authenticated` y el rol de ejecución. Conservar el acceso de servicio separado del rol ordinario. Detener trabajos y escrituras de forma coordinada.
2. **Comprobación previa.** Repetir la consulta de catálogo en modo de solo lectura. Comparar la salida con el corte inicial. Confirmar ausencia de las tablas nuevas y de objetos homónimos de otro tipo, funciones o esquemas incompatibles. Una discrepancia, un historial aparecido desde la revisión o un bloqueo inesperado obliga a detenerse y recalcular el plan. No confiar en `IF NOT EXISTS` como prueba de equivalencia.
3. **Conservación.** Con autorización posterior, registrar localmente para la ventana recuentos, claves y huellas agregadas por tabla y ámbito, revisiones de proyectos, hashes de fuentes, relaciones y comprobantes sin exportar contenido sensible. Comparar antes y después en ausencia de escrituras concurrentes. Incluir los roles esperados, relaciones huérfanas y permisos de acceso a proyectos de prueba. Si no se puede asegurar una comparación fiable, no iniciar el bloque.
4. **Estructura.** Aplicar A → B → C en transacciones independientes por bloque, respetando el orden del inventario. El ensayo retira en memoria solo los delimitadores exteriores de cada archivo comprobado para evitar confirmaciones intermedias. No concatenar scripts que conserven sus `COMMIT` dentro de otra transacción. En el ensayo se usaron 3 segundos para adquirir bloqueos y 30 segundos por sentencia. Revisar esos límites en la copia. El control de cada bloque debe preceder a su confirmación y repetirse tras ella. No se migra contenido de los proyectos existentes a las nuevas tablas.
5. **Pausa de compatibilidad.** Las nuevas tablas cambian las rutas de la aplicación que detectan el registro de modelos. Verificar lectura y guardado de un proyecto sintético, apertura de fuentes y relaciones, RLS, rechazo entre empresas y permisos de lector. Revisar que el disparador de 11 solo intervenga en futuras eliminaciones de referencias de modelos. No efectuar eliminaciones de prueba en producción.
6. **Privacidad.** Abrir una ventana separada únicamente cuando la aplicación y los consumidores sean compatibles. Comprobar el control previo en los ajustes externos y de PostgreSQL. Si existe otro, detenerse. Aplicar 16 y 17 en una transacción, manteniendo el tráfico suspendido hasta verificar la recarga de PostgREST y el comportamiento con sesión autorizada, pendiente, bloqueada y de recuperación. Si D se difiere, 16 y 17 deben seguir pendientes en el historial.

## Conciliación del historial

No ejecutar un envío masivo de migraciones, un reinicio ni una reparación automática. El orden físico previsto intercala versiones antiguas pendientes con otras ya materializadas. Un envío basado solo en fechas puede repetir cambios sobre tablas existentes.

- Proponer como línea base de equivalencia 01, 02, 03, 04, 06, 07, 08 y 15. Requiere revisión del resultado acumulado y del contenido inicial de roles antes de reconocerlas. Documentar su origen como equivalencia verificada, sin inventar fechas históricas de ejecución.
- Mantener un registro externo de cada bloque confirmado con versión, huella, hora, responsable y pruebas. Recomiendo reconstruir el historial oficial después de aprobar y comprobar A, B y C. En ese punto se esperan las **15 primeras versiones**. Dejar 16 y 17 pendientes hasta la validación de D. No marcar como aplicada una versión ausente o con discrepancias.
- Ensayar previamente en una copia la creación del historial ausente y la operación de reconocimiento de versiones con la CLI aprobada. La [referencia de Supabase para reparar el historial](https://supabase.com/docs/reference/cli/supabase-migration-repair) explica que marcar una versión como aplicada inserta un registro. Es una escritura administrativa, no ejecuta el SQL de la versión. El cotejo de versiones por sí solo no comprueba las definiciones. Este ensayo no ejecutó la reparación del historial.
- Si la CLI no admite inicializar el historial vacío en ese destino, detener la reparación. No inventar una tabla de control propia en producción. Revisar con el administrador el mecanismo compatible. Antes de reactivar automatizaciones, cotejar el listado de versiones y comprobar en simulación que solo quedarían las versiones expresamente diferidas, o ninguna tras D.

## Puntos de control y retorno

| Corte | Tablas de la aplicación | Firmas | Control de privacidad |
|---|---:|---:|---|
| Base | 13 | 93 | Ausente |
| A | 14 | 99 | Ausente |
| B | 24 | 159 | Ausente |
| C | 31 | 203 | Ausente |
| D | 31 | 204 | Instalado y con bloqueo |

Los recuentos son indicadores auxiliares. Exigir coincidencia de las definiciones y permisos revisados, integridad de los datos y pruebas funcionales. La huella agregada de cada corte se calcula como SHA-256 del diccionario `signatures` serializado con `json.dumps(..., sort_keys=True)`. Se excluye el estado del historial para poder verificarlo por separado.

| Corte | Huella de las firmas en PostgreSQL 17 |
|---|---|
| Base | `98d33efe2f787c38cb0693887c8b7b070dbff753d105637766757a6b944ff212` |
| A | `5ac162f35bf2f44f8e28e7d0a1dae7c0c1afcf4ad0cc60f7d5d73ab22155f374` |
| B | `f3457f7194c8cc1dd80a9a2d2bf87626f5c603a2e8fd4723ebb7945b34a2e000` |
| C | `018708bd66083b554dbcc441942b242c0e2eaeff361778de0fc9ad9ab35ffcf9` |
| D | `88f5f40dca11728f75e46afdd7212b3e31af51ef7f9dc6af7bc7f5af901d2971` |

**Si falla una comprobación antes de confirmar**, revertir la transacción del bloque y comprobar de nuevo estructura, permisos y datos. Suspender las etapas posteriores. Si se perdió la conexión al confirmar, determinar el estado efectivo antes de reintentar.

**Si un bloque ya se confirmó**, conservar las tablas y cualquier escritura posterior. No intentar deshacerlo eliminando tablas, revirtiendo el historial o desactivando RLS. Mantener los consumidores afectados en mantenimiento, comparar el último corte válido y acordar una corrección hacia adelante. En D, mantener cerrado el acceso afectado hasta validar una versión compatible. Ante posible pérdida, restaurar en una ubicación separada y conciliar las diferencias con autorización específica. Este ensayo cubre reversión transaccional previa a la confirmación. No acredita una restauración del servicio alojado.

## Pruebas realizadas en desarrollo

Desde la raíz del proyecto y con las imágenes de Docker del [laboratorio local](../backend/tests/privacy_local_lab.py) disponibles, los siguientes comandos crean contenedores efímeros. No requieren conexión a Supabase remoto.

```powershell
python -B -m backend.tests.privacy_local_lab --reconcile
python -B -m backend.tests.privacy_local_lab --partial
```

- [Ensayo por bloques](../backend/tests/reconciliation_lab.py) realizado dos veces. Se generaron 17 filas de base en las 13 tablas de aplicación existentes, incluidos un comprobante, preferencias, eventos, un proyecto en revisión 7, una relación N:1 confirmada y dos fuentes XLSX sintéticas con 288 ventas y seis artículos. Se comparó el contenido de todas las filas originales después de cada fallo y cada aplicación. Los dos libros se recuperaron y coincidieron con sus tablas de origen.
- Se simuló una tabla de preferencias incompatible y un control previo ajeno. Ambos casos detuvieron la operación. Se provocó un fallo SQL al final de cada uno de los cuatro bloques y se verificó la reversión de estructura y datos. Un intento de repetir el plan completo fue rechazado.
- La actualización terminó con las 204 firmas y el estado del catálogo de la instalación limpia de referencia. Las tres integraciones de PostgreSQL pasaron tras la actualización parcial. Se comprobaron dos identidades, cambio de empresa, permisos de lectura y escritura, revocación, bloqueo con sesión previa y privacidad.
- Los ensayos utilizan una reconstrucción sintética. No miden la carga, la duración de bloqueos ni la restauración de una copia real. No se ejecutó ninguna migración, reparación del historial, actualización de configuración ni despliegue en producción.

[Antecedentes de seguridad y privacidad](AREX_P1_SUPABASE_SEGURIDAD_PRIVACIDAD.md)
