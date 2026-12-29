# AREX IA · F0 y F1 en desarrollo

**23 de diciembre de 2026 · Vista previa asistida de Consolidación de Datos**

[Alcance acordado en la auditoría](AREX_AUDITORIA_AUTOMATIZACION_IA.md). El piloto es privado, de solo lectura y limitado a fuentes y columnas, y a ventas netas por familia para todo el período. No se habilitan guardado por IA, ejecución de recetas, modificación del modelo ni publicación en Dashboard. La etapa D sigue pendiente y separada de este piloto.

## Uso en desarrollo

1. Abrir Consolidación de Datos y seleccionar el proyecto. Cargar fuentes con filas y encabezados. El botón **Analizar con AREX** está junto al selector.
2. Elegir las fuentes en el panel. La selección se comparte con el chat del proyecto. Por defecto incluye las fuentes con datos. Se puede excluir, por ejemplo, una segunda versión de Ventas para resolver una ambigüedad.
3. Escribir «Fuentes y columnas» o «Ventas netas por familia» y pulsar **Ver plan y resultado**. También se puede usar «AREX, muéstrame las ventas por familia» en el chat del proyecto o en su conversación de voz. El contexto de modelo publicado sigue siendo independiente.
4. Revisar los nombres de columna, la dirección, las filas comparadas y el desglose. Si se solicita aclaración, ajustar la selección o reformular. El piloto no aplica filtros temporales ni sustituye una solicitud de margen por ventas. Una revisión desactualizada requiere volver a abrir el proyecto.

## F0 · Referencia y política del piloto

El control [arex_f0_control.json](../backend/tests/arex_f0_control.json) se fija por versión y huella SHA-256 de su texto UTF-8 con saltos LF. La prueba comprueba la huella y calcula los resultados sobre una réplica sintética que incluye un importe negativo. La comprobación de integridad técnica no equivale a la firma del dueño de datos. La aprobación empresarial del caso y de las reglas sigue pendiente.

| Control | Referencia |
|---|---|
| Fuente y maestro | 01_Ventas, hoja Ventas y 02_Maestros, hoja Articulos |
| Grano | Una clave de línea o venta única por fila, 288 filas y 6 artículos |
| Clave | Articulo_ID textual de seis posiciones en la muestra, N:1, filtro de artículos hacia ventas |
| Cobertura | 288 coincidencias, 282 repeticiones válidas en ventas, cero huérfanos, sin duplicados en el maestro |
| Total de Venta_Neta_RD | 8.227.200,00 DOP |
| Subtotales por familia, ordenados por importe | 648.000,00 · 2.612.400,00 · 4.966.800,00 DOP |
| Artículo de referencia 000101 | 720.000,00 DOP en el patrón de control |

**Alcance de los datos.** El usuario autenticado solo consulta su proyecto en el ámbito activo. La empresa del encabezado X-AREX-Company debe coincidir con la solicitud. La ruta verifica membresía y capacidad de consulta antes y después del cálculo y exige permiso de voz para ese canal. Se rechazan entradas mixtas, historial conversacional, fuentes repetidas o ajenas y revisiones obsoletas. Una lectura persistente comprueba la revisión también en la tabla del proyecto bajo el rol y ámbito actuales.

**Reglas conservadoras.** Se necesita una única columna de venta neta y una de familia en fuentes diferentes. Se admiten, entre otros, Venta_Neta_RD, Venta_Neta o Ventas_Netas, Familia, Venta_ID o Linea_ID, Moneda, y una misma clave Articulo_ID, Product_ID o SKU por lado. Los alias completos están en la función `_mapping`. No se interpreta «Total» como importe neto. Se exige moneda única declarada con tres letras y DOP para Venta_Neta_RD. El código de moneda no se contrasta contra una tabla externa. No se convierten monedas. Solo se admiten importes finitos de hasta dos decimales y valor absoluto inferior a 100.000.000.000, hasta 250.000 filas por tabla y 100 familias. El cálculo usa centavos enteros. Una factura con varias líneas necesita un identificador inequívoco de línea.

Se valida la totalidad de las claves y se exige coincidencia directa también después del diagnóstico normalizado. Se permiten únicamente combinaciones directas N:1 de ventas a artículos en una proyección efímera. No se activa ninguna relación del proyecto. Una relación previamente rechazada, inactiva, con dirección incompatible, duplicada entre las dos tablas o con claves distintas bloquea el piloto. Las rutas indirectas, 1:1, N:N, claves compuestas y la edición de modelos quedan fuera. El control compara por familia y en total tanto filas como centavos con una segunda suma construida por correspondencia exacta, sin ejecutar otro cruce. Ante discrepancias no se entregan cifras.

## F1 · Integración

- [Contrato tipado](../backend/schemas/arex.py) y [ruta del asistente](../backend/api/routes/arex.py). Se reutiliza POST /api/v1/arex/chat/stream con el objeto project que contiene project_id, storage_mode, revision y source_ids. Mantiene el límite de solicitudes, la autenticación y la aceptación de privacidad del chat.
- [Lecturas del proyecto](../backend/services/arex_agent/project_preview.py). Las herramientas internas de manifiesto y ventas se eligen mediante expresiones admitidas, antes de la selección del proveedor. No se incluyen herramientas de proyecto en el registro de llamadas libres del proveedor. El motor analítico existente se ejecuta con límite de concurrencia, sin caché y con una configuración temporal. La evidencia incluye IDs de origen y maestro, fechas de carga, revisión, columnas y totales.
- [Panel y ficha](../frontend/native/js/modules/consolidation-preview.js), [Consolidación](../frontend/native/js/modules/consolidation.js), [contexto](../frontend/native/js/services/agent.js) y [chat](../frontend/native/js/modules/arex-chat.js). Los tres accesos comparten el contrato y la presentación. El resultado se descarta al cambiar de contexto. El panel de filas conserva su estado independiente.
- El texto de la consulta del piloto y las tablas no se envían a un modelo externo. En voz real la transcripción usa la configuración personal de voz ya existente y el audio viaja al proveedor seleccionado. No hay interpretación abierta por LLM en el piloto. La respuesta local incluye una ficha verificable y el resumen numérico sale del mismo resultado. Estas garantías se limitan al contexto del proyecto. El chat general no se certifica con estas pruebas.

## Evidencia de desarrollo

**Importación de referencia.** En un proceso local sin credenciales, FastAPI TestClient con usuario de prueba simulado creó un proyecto temporal (201), inspeccionó los cuatro libros de ejemplo 01 a 04 (200) e importó las ocho hojas (201). Se ejecutó el mismo mensaje primero con las ocho fuentes y luego con Ventas y Articulos. Coincidieron el total y los tres subtotales de control, la longitud de las claves y las 282 repeticiones. El manifiesto del proyecto antes y después fue idéntico. La lectura puede renovar la caducidad de una sesión temporal.

**Pruebas reproducibles.** [test_arex_project_preview.py](../backend/tests/test_arex_project_preview.py) incluye datos sintéticos y un navegador Chromium dirigido al backend local mediante TestClient. El navegador compara el contenido enviado por el botón, chat y conversación de voz con dobles de micrófono, transcripción y síntesis. Comprueba también la retirada de resultados al cambiar selección, la apertura de otro proyecto y la vista normal de filas. Se comprueban fuentes ajenas, capacidades, cambio de revisión, discrepancia de importes, ambigüedad, monedas mixtas, nulos, duplicados y claves huérfanas.

Desde la carpeta de la aplicación, con dependencias de desarrollo instaladas y sin credenciales, ejecutar `python -B -m pytest -p no:cacheprovider -q backend/tests/test_arex_project_preview.py`. Para la regresión general se usó el [lanzador aislado de la auditoría](AREX_EVIDENCIA_AUTOMATIZACION_IA.md) con integración PostgreSQL desactivada.

**Modelo preexistente.** Como preparación independiente del piloto se ejecutó la detección normal en el proyecto temporal de prueba. Se encontraron 17 propuestas y una correspondencia entre las dos hojas de interés. Tras confirmarla por la API ordinaria, se volvió a consultar la revisión actual con el asistente. Devolvió el mismo total y la vista previa dejó intacto el manifiesto con la relación confirmada.

| Serie de desarrollo | Resultado |
|---|---|
| Pruebas nuevas F0 y F1 | 17 aprobadas, incluidas en el total Python |
| Backend e infraestructura Python | 502 aprobadas, 3 omitidas, 7 advertencias en 84,20 s |
| Frontend e infraestructura Node | 54 aprobadas |
| Control estático | git diff --check sin errores |

**Límites de verificación.** Se comprobó el aislamiento de dos empresas con proyectos temporales distintos y membresía simulada, incluido acceso cruzado por un mismo usuario autorizado en ambas y cambio de identidad. La revisión de otra réplica se simuló con una transacción de lectura de prueba. La integración PostgreSQL en test_consolidation_postgres_integration.py se omitió en las líneas 47, 290 y 665 porque requiere activación y usuarios autorizados. Quedan pendientes la validación empresarial del control, las pruebas de permisos RLS con identidades de desarrollo y la verificación del proveedor de voz real. No se certifican producción, RLS ni recuperación distribuida con esta ejecución.

No se realizaron cambios en Supabase, migraciones, despliegues, reinicios de producción, commits ni push. F2 y las fases posteriores no están implementadas en esta entrega.
