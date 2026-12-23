# AREX · Supabase, seguridad y privacidad · Seguimiento P1

**23 de diciembre de 2026 · Código corregido en desarrollo. Producción inspeccionada exclusivamente en lectura.**

[Auditoría original](AREX_AUDITORIA_INTEGRAL_MOTOR_ANALITICO.md) · [Primera ronda de correcciones](AREX_CORRECCIONES_P0_P1_DESARROLLO.md)

## Decisión

Se verificó la corrección de los controles de acceso y del diagnóstico en el laboratorio. Mantener pendiente la promoción a producción. El proyecto Supabase vinculado tiene seis de las 23 tablas privadas de la versión local y carece del control previo de privacidad de la API de datos. El mensaje histórico de Supabase sigue sin poder asociarse a una petición concreta. No se encontró evidencia de que falten las tres tablas de persistencia de Consolidación.

## Inspección de producción

Se comprobó que el proyecto vinculado coincide con la URL de Supabase del entorno de AREX. Se utilizó la CLI de Supabase 3.8.0 con `db query --remote --read-only` para consultas SELECT de catálogos y `config diff` para la comparación de configuración. PostgreSQL devolvió `transaction_read_only = on`. [Referencia del modo de lectura de Supabase](https://supabase.com/docs/reference/api/v1-read-only-query). No se consultaron filas de usuarios, recibos ni proyectos. No se ejecutaron cambios de esquema, de datos ni de configuración, ni se iniciaron sesiones de usuarios de producción.

| Comprobación | Resultado observado | Interpretación |
|---|---|---|
| Historial | No existe el esquema `supabase_migrations` ni `schema_migrations`. La consulta inicial de versiones devolvió 42P01, confirmado posteriormente mediante el catálogo. | No se puede deducir qué versiones se registraron por otros medios. Evitar una sincronización automática de todo el directorio. |
| Empresas y cuentas | Existen las seis tablas principales de empresas, membresías, perfiles, roles, suscripciones y preferencias de usuario con RLS, además de las funciones de contexto, membresía, administración y bloqueo consultadas. | Presencia de objetos. No se comparó todo el SQL de cada función ni se probaron usuarios remotos. |
| Persistencia de Consolidación | `consolidation_projects`, `consolidation_sources` y `consolidation_relationships` presentes con las columnas esperadas, siete índices en conjunto, RLS y seis políticas del rol de ejecución. | Las políticas consultadas incluyen comprobaciones de actor y ámbito. Las de gestión contemplan administrador y analista. No se realizaron escrituras de prueba remotas. |
| Rol de ejecución | Sin login directo, superusuario ni excepción a RLS. Cuenta con acceso al esquema, ejecución de `access_level()` y permisos de lectura y escritura en las tres tablas. Las seis tablas privadas tienen RLS y no dan acceso CRUD directo a `anon` o `authenticated`. | No se comprobó qué credencial usa cada contenedor de Cloudflare. |
| Privacidad | Tabla con RLS, políticas de lectura e inserción propias y RPC con permisos del invocador. El usuario autenticado puede insertar la versión, sin fijar identidad ni fecha. Sin permisos generales de modificación o eliminación. Sin ejecución anónima de la RPC. | Compatible con los controles inspeccionados de la primera migración de privacidad. No repetirla. |
| Control previo de PostgREST | No existe `arex_privacy.require_acceptance()` ni se encontró un `pgrst.db_pre_request` configurado en los ajustes de rol y base consultados. | El control AREX previsto no está instalado. La configuración externa de PostgREST no quedó verificada. |
| Supabase Auth | Confirmaciones de correo y SMS activadas. URL principal en el dominio raíz de AREX. Redirecciones con comodines para el sitio, el Worker de pruebas y dos direcciones de desarrollo en el puerto 8010. | Separar destinos de pruebas y acordar direcciones exactas de producción antes de una futura actualización. [Guía oficial sobre redirecciones](https://supabase.com/docs/guides/auth/redirect-urls). |
| Cloudflare | El Worker de pruebas incluido en las redirecciones respondió 200 a GET de portada, configuración pública y salud. Coincide el proyecto Supabase, las dos cabeceras de protocolo indican `import-v2` y las respuestas llevan `no-store`. La portada no referencia la hoja de privacidad local. | Es una comprobación pública del Worker de pruebas. No acredita que sea el dominio final ni identifica la versión del backend. La sesión de administración local de Cloudflare estaba vencida. No se renovó. Quedan sin verificar variables internas, secretos, enlaces, réplicas, imagen y registros históricos. |

### Diferencias que se deben conciliar

| Migraciones locales | Estado material observado |
|---|---|
| 20261214000100 | Falta `public.preferencias_apariencia`. Existe `preferencias_usuario`. |
| 20261220000100 y 20261220000200 | Faltan las diez tablas de datos maestros y ejecución. |
| 20261221000100 | Faltan las cuatro tablas de publicación de modelos. |
| 20261221000200, 20261221000300 y 20261221000400 | Faltan definiciones de paneles, planes de compras y ejecuciones predictivas. |
| 20261222000100 | Tabla y RPC de recibos presentes. No se presupone inscripción en un historial. |
| 20261222000200 | Falta el control previo de la API de datos. Requiere cliente compatible y revisión de otros consumidores del servicio. |
| 20261223000100 | Nueva migración local que requiere el control previo y la función de bloqueo. Probada solo en contenedores desechables. |

El archivo [arex_catalog_check.sql](../backend/tests/arex_catalog_check.sql) contiene un SELECT de comprobación común al laboratorio y a la revisión remota. Su resultado resume indicadores de estructura y permisos. No sustituye una comparación completa de definiciones.

## Correcciones de desarrollo

- `backend/security.py` distingue el rechazo de credenciales (401) de problemas de transporte o indisponibilidad de Auth (503). El control de recuperación de contraseña sigue vigente.
- `backend/services/privacy.py` distingue errores de sesión, permisos y disponibilidad. Exige un recibo válido del usuario y de la versión correspondiente. Solo la ausencia confirmada del recibo activa el aviso de aceptación pendiente. Un fallo de verificación mantiene cerrado el acceso.
- `backend/services/projected_settings.py` identifica fallos del servicio de membresías, permisos y sesiones. `backend/services/arex_agent/storage.py` distingue la imposibilidad de asumir el rol del servidor de un rechazo de permisos del usuario.
- `backend/main.py` amplía la referencia de solicitud y la política de caché privada a las rutas de negocio y privacidad. La validación de privacidad evita devolver campos inesperados. Los diagnósticos nuevos usan categorías, estados y referencias sin registrar cuerpos, JWT ni cadenas de conexión.
- `frontend/native/js/components/privacy-gate.js` informa de sesión caducada o acceso denegado y muestra la referencia de soporte ante errores de servicio.
- [Migración de sesiones bloqueadas](../supabase/migrations/20261223000100_privacy_blocked_sessions.sql) comprueba identidad, recuperación y bloqueo antes de permitir las rutas de recibos. Mantiene permisos del invocador y conserva la selección del control de PostgREST.

## Evidencias y reproducción local

| Ejecución | Resultado |
|---|---|
| `python -B -m pytest -p no:cacheprovider -q backend/tests` con entorno aislado | 483 aprobadas, tres integraciones optativas omitidas y siete advertencias, entre ellas las de Starlette, pandas y NumPy. |
| `python -B -m backend.tests.privacy_local_lab` | Instalación limpia con 17 migraciones, 23 tablas privadas, seis políticas de Consolidación y tres pruebas de integración PostgreSQL aprobadas. |
| `python -B -m backend.tests.privacy_local_lab --partial` | Reproducción sintética de las ausencias observadas y actualización a la misma estructura final. Las mismas tres integraciones pasaron de nuevo. |
| `node --test` sobre los diez archivos de pruebas de frontend nativo | 41 aprobadas. |
| Pruebas sin conexión de infraestructura | Siete pruebas de Node sobre Worker y proxy y dos de pytest en `infra/test_cloudflare.py` aprobadas. |
| Docker local sin red, salida temporal con las reglas de inclusión del repositorio y las copias de backend y frontend nativo | 185 archivos. Sin perfiles, rutas de pruebas, configuración local de credenciales ni archivos ajenos a la lista permitida. Se comprobó la inclusión de los módulos de privacidad y exportación. No se construyó ni se publicó la imagen final. |

El laboratorio usa PostgreSQL, Auth y PostgREST locales. Necesita Docker con las imágenes indicadas en [privacy_local_lab.py](../backend/tests/privacy_local_lab.py) disponibles. Se probaron dos usuarios y dos empresas, permisos de lectura y escritura, cambio de ámbito, revocación de membresía y bloqueo con un JWT emitido antes del bloqueo. Diez aceptaciones concurrentes produjeron un solo recibo. La caducidad y los fallos de red se probaron mediante respuestas simuladas del SDK y del navegador. La prueba de bloqueo sí utilizó una sesión real de laboratorio.

**Sobre el 503 original.** En la base parcial de desarrollo una consulta sin filas de `published_models` produjo SQLSTATE 42P01 y un 503 específico de migraciones. Tras la reversión se pudo consultar `consolidation_relationships` con el rol restringido. Tras completar el esquema también funcionó la consulta de modelos. Esto prueba la clasificación y la recuperación. No demuestra que la confirmación histórica de una relación consultara esa tabla. El 422 por fechas de Excel corresponde a un problema distinto, resuelto en la ronda anterior.

## Pendientes antes de autorizar cambios remotos

1. Conciliar definiciones, dependencias e historial con el responsable de la base. Conservar los objetos ya presentes y revisar el paquete de archivos sin seguimiento en Git. El ensayo parcial reproduce una selección de módulos, no una copia de producción.
2. Validar con acceso administrativo de lectura el destino definitivo, la versión y las variables del contenedor, sin extraer secretos. Separar el Worker de pruebas del proyecto real según la decisión de operación.
3. Verificar compatibilidad de todos los clientes y consumidores de la API de datos antes de activar el control previo. La instalación prematura puede bloquear sesiones existentes. Repetir la matriz de permisos en un entorno previo al despliegue.
4. Ante una nueva incidencia conservar hora, operación, estado y referencia de solicitud. Cruzar la referencia con etapa y código en los registros internos. Sin registros de la petición anterior la causa histórica sigue abierta.

No se ejecutaron migraciones remotas, cambios de configuración, despliegues, commits ni publicaciones. Las pruebas de escritura se realizaron exclusivamente en desarrollo.
