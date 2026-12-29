# AREX IA · F4 en desarrollo

**Fecha de verificación** · 24 de diciembre de 2026

La [fase F4 del informe](AREX_AUDITORIA_AUTOMATIZACION_IA.md#14-ruta-de-implementación-para-aprobación-posterior) incorpora ejecuciones recuperables y permisos sobre el análisis asistido de ventas de [F3](AREX_AUTONOMOUS_F3_DESARROLLO.md). El diseño de persistencia y RLS se aprobó para un PostgreSQL local descartable con datos sintéticos. Queda desactivado por defecto y excluido de las migraciones de Supabase.

## Qué puede probarse

En un laboratorio habilitado, abrir un **proyecto guardado** y elegir **Consolidación de Datos → Analizar con AREX → Indicadores de ventas → Ejecutar en segundo plano**. El botón utiliza las fuentes y filtros del formulario. La vista previa inmediata continúa disponible para proyectos temporales. Guardar el proyecto sigue siendo una acción explícita.

Se puede cerrar la vista, volver al proyecto y seleccionar una ejecución privada. La bandeja muestra la revisión, los pasos realmente verificados y la secuencia de eventos con su hora. **Cancelar ejecución** impide la confirmación de un trabajo pendiente. **Reanudar** vuelve a comprobar la identidad, el ámbito, los permisos y la revisión. Una reserva aún vigente impide que otro consumidor se apropie de la tarea.

El plan asistido tiene dos pasos. El primero comprueba el manifiesto de fuentes y relaciones de la revisión. El segundo ejecuta el catálogo y la conciliación independiente de F3. Se conserva el resultado agregado junto con el recibo de finalización. Si el paso se interrumpe antes de confirmar, puede repetirse el cálculo de lectura. Solo se admite un resultado confirmado. Una revisión posterior oculta el informe anterior.

## Contrato HTTP

Todas las rutas están bajo `/api/v1/arex/project-runs`. Se usa la autenticación de AREX y, en ámbito empresarial, la empresa activa de `X-AREX-Company`. Las respuestas de ejecución son privadas y sin caché.

| Método y ruta relativa | Comportamiento |
|---|---|
| POST en la ruta base | Plan cerrado con proyecto persistente, revisión, fuentes, empresa, clave de idempotencia UUID y opciones de ventas. Devuelve 202, ID y Location. La misma solicitud recupera el ID. Cambiar los parámetros con la misma clave produce 409 |
| GET `?project_id=…` | Disponibilidad y hasta 20 ejecuciones propias del proyecto, priorizando las pendientes |
| GET `/{id}?after=N` | Estado, paso, secuencia, eventos posteriores a N, disponibilidad de acciones y resultado si sigue vigente |
| POST `/{id}/cancel` | Invalida la reserva y registra la cancelación. Preserva estados terminales |
| POST `/{id}/resume` | Requiere una nueva petición autenticada. Rechaza una reserva vigente o un estado terminal. La capacidad saturada devuelve 429 |

## Garantías y límites

- **Ámbito.** La identidad sale de la sesión. El servicio utiliza `storage.transaction`, el rol `arex_agent_runtime` y RLS forzada. Se requieren proyecto propio y ámbito personal, administrador de empresa o analista. Los eventos heredan el aislamiento de la tarea. El rol carece de DELETE en la cola y de UPDATE sobre la identidad, plan, revisión e idempotencia.
- **Permisos.** Se revisan al admitir, reclamar, renovar y confirmar, y al entregar el resultado. La pérdida de membresía corta el acceso a la fila. Si se retira la capacidad de consulta, el consumidor no puede confirmar. Tras restablecer el acceso, se requiere reanudación cuando el estado quedó en espera.
- **Privacidad.** La tabla conserva referencias, filtros, huellas, estado, resultado agregado y los metadatos de columnas de la ficha. Los filtros y encabezados pueden ser sensibles. No se duplican los libros, filas de entrada, conversaciones, JWT ni claves de proveedor. El canal de texto se resuelve localmente. El contrato de voz verifica la disponibilidad de la clave personal del proveedor seleccionado. Si se pierde, queda en espera. No se envía audio ni se invoca un proveedor para calcular ventas.
- **Concurrencia.** Clave única por actor, ámbito, proyecto y solicitud. Se reserva con `FOR UPDATE SKIP LOCKED`, generación y titular nuevos. La transacción de reserva se cierra antes de procesar con pandas. Se comprueba la vigencia de la reserva al confirmar. Los cambios del paso y el evento se guardan juntos. La huella de la salida se comprueba antes de entregarla.
- **Presupuesto.** Dos consumidores por proceso, seis plazas entre ejecución y espera en memoria y máximo de seis pendientes por actor y ámbito. Reserva de 45 segundos renovable cada cinco, con tope de tres minutos por intento. Se admiten hasta tres intentos por paso. Los errores transitorios 429 y 503 durante la lectura permiten dos reintentos adicionales con espera creciente y aleatoria. Se conservan los límites de volumen de F3 y un máximo de 1.000.000 de bytes por ficha serializada en el servicio.
- **Cancelación.** Las operaciones de pandas en curso pueden terminar. Se comprueba la interrupción entre consultas y por lotes de 4.096 líneas del control independiente. Una confirmación posterior a la cancelación se descarta.
- **Recuperación.** No hay exploración global ni credenciales almacenadas para ejecutar en nombre de un usuario ausente. Tras un reinicio, se vuelve a autenticar el acceso y se reanuda desde el último paso confirmado cuando vence la reserva. Si el proceso se detuvo entre la admisión y el lanzamiento o no había plazas, la tarea queda en cola y se puede reanudar desde la bandeja. Se consulta el estado cada 2,5 segundos mientras la ficha está abierta y activa.

## Evidencias de desarrollo

| Criterio del informe | Resultado observado |
|---|---|
| Duplicados | Dos solicitudes concurrentes con la misma clave devolvieron un solo ID. El cambio de filtros con la misma clave devolvió 409. Dos consumidores concurrentes obtuvieron una sola reserva |
| Cancelación | Se canceló una tarea reservada. El consumidor anterior no pudo confirmar ni volver a reservarla. Cancelar una ya completada conservó su resultado |
| Interrupción y recuperación | Se confirmó el primer paso, se reservó el segundo y se forzó el vencimiento en la base efímera. Dos procesos Python nuevos compitieron por recuperar la venta sintética de 715,00 USD. La secuencia tuvo un único evento final. Una prueba separada comprobó 409 antes del vencimiento y 202 después mediante la API |
| Pérdida de clave | Se retiró una clave sintética tras la reserva. Se impidió el avance, se verificó la espera y se reanudó tras reponerla. La clave y el valor señuelo de una fila no aparecieron en la tabla de tareas |
| Revocación | Al retirar la capacidad de consulta se impidió confirmar y leer el resultado. Al inactivar la membresía de empresa se rechazó el acceso en PostgreSQL |
| Aislamiento | Dos actores y dos empresas con membresías cruzadas, más contexto personal. RLS rechazó inserciones ajenas y ocultó filas de otras identidades tanto para lectura como para actualización. Se verificó que el runtime carece de superusuario, BYPASSRLS y DELETE |
| Reintentos y cupo | Tres intentos ante un 503 sintético repetido, dos eventos de reintento y final fallido controlado. La séptima admisión pendiente devolvió 429 |
| API y navegador | FastAPI respondió 202 y entregó 100,00 USD con tres artículos y corte al 10 de marzo de 2025. Chromium obtuvo 50,00 USD con dos artículos y el mismo corte. Tras volver a abrir el panel se recuperó la ficha con un solo POST de ejecución |
| Conservación | Igualdad exacta de metadatos y bytes de los artefactos PostgreSQL antes y después de las consultas, más huellas semánticas de los DataFrames. Se ocultó el resultado tras cambiar la revisión del proyecto sintético. No se emplearon archivos de clientes |

### Regresión final

| Ejecución | Aprobadas | Fallidas |
|---|---:|---:|
| Python, backend/tests e infra/test_cloudflare.py con integraciones deshabilitadas | 549 | 0 |
| JavaScript, frontend/native/tests y pruebas locales de infraestructura | 54 | 0 |
| Integración PostgreSQL en el laboratorio de Docker | 3 | 0 |
| **Total sin duplicar las pruebas de integración** | **606** | **0** |

La ejecución general omitió las tres pruebas PostgreSQL que después se contabilizan por separado en el laboratorio. Hubo siete advertencias de bibliotecas en la regresión Python, incluidas las de TestClient y NumPy. Los escenarios adicionales del laboratorio F4 con aserciones y Chromium finalizaron correctamente y no se suman como casos de pytest. Los rechazos de permisos esperados en las pruebas negativas aparecen en los registros como 42501, 403, 404 o 409.

### Reproducción y archivos

El laboratorio requiere Docker Desktop local y las imágenes existentes de PostgreSQL 17 y GoTrue v2.199.0. Se ejecutó desde la raíz de analizador_compra con la lectura de .env desactivada y sin claves reales ni conexiones de producción.

```powershell
python -B -m backend.tests.privacy_local_lab --f4
```

La opción crea un entorno temporal con puertos locales, credenciales aleatorias y cuentas de ensayo. Usa únicamente el esquema anterior a D y el [SQL de laboratorio](../backend/tests/arex_f4_local.sql). El proceso termina antes de la rama de D y retira los contenedores de prueba. La aplicación no queda conectada al laboratorio. El servicio requiere la opción explícita `AREX_F4_LOCAL=1` y PostgreSQL en 127.0.0.1. El esquema no se aplica al iniciar FastAPI.

- [Contrato de entrada](../backend/schemas/arex.py), [rutas](../backend/api/routes/arex_runs.py) y [registro en AREX](../backend/api/routes/arex.py).
- [Cola, permisos y consumidor](../backend/services/arex_agent/project_runs.py), [vista del proyecto](../backend/services/arex_agent/project_preview.py) y [controles de cálculo](../backend/services/arex_agent/sales_analysis.py).
- [Bandeja](../frontend/native/js/modules/consolidation-runs.js), [formulario](../frontend/native/js/modules/consolidation-preview.js) y [estilos](../frontend/native/css/modules/consolidation.css).
- [Pruebas sin conexión](../backend/tests/test_arex_project_runs.py), [arranque aislado](../backend/tests/privacy_local_lab.py), [pruebas de integración F4](../backend/tests/arex_f4_lab.py) y [regresión PostgreSQL](../backend/tests/test_consolidation_postgres_integration.py).

## Alcance pendiente

Se comprobó la recuperación con procesos nuevos y vencimiento inducido de la reserva. No se reinició un contenedor de producción ni se probó un corte físico del servidor. El laboratorio creó cuentas locales de Auth y ejercitó RLS real. La identidad HTTP y la verificación empresarial de FastAPI se sustituyeron por dobles en el recorrido web. No se certifica Supabase remoto, revocación en el proveedor de identidad, audio real, capacidad máxima bajo carga o continuidad sin tráfico en Cloudflare.

Para una habilitación fuera del laboratorio hace falta revisar la retención de resultados y filtros, medir capacidad con carga representativa, verificar autenticación y caducidad reales y aprobar por separado el esquema y su operación. Las ejecuciones se vinculan al proyecto y el laboratorio conserva los resultados hasta su retirada. F5 se implementó y pasó el laboratorio local; su alcance limitado y sus brechas están documentados en [F5](AREX_AUTONOMOUS_F5_DESARROLLO.md). No se implementó escritura autónoma sobre fuentes ni se certificó operación desplegada. No se modificó producción ni el historial de migraciones. No hubo despliegues, commits ni push.
