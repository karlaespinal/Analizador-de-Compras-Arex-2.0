# AREX IA · F3 en desarrollo

**Estado.** Criterios de catálogo y conciliación de ventas verificados en desarrollo local. La vista es privada y de solo lectura. El cálculo utiliza el motor analítico existente. El catálogo vive durante la consulta y no reemplaza las definiciones del usuario. Se mantiene la opción rápida de ventas por familia de F1 y la creación de copias con aprobación de F2.

Referencias de alcance en la [fila F3 del informe](AREX_AUDITORIA_AUTOMATIZACION_IA.md#14-ruta-de-implementación-para-aprobación-posterior) y el [catálogo de KPI](AREX_CATALOGO_KPI_AUTOMATIZACION.md).

## Uso

1. Abrir **Consolidación de Datos** en un proyecto o en la copia aprobada de F2. Seleccionar las ventas y el maestro de artículos.
2. Elegir **Analizar con AREX → Indicadores de ventas**. Opcionalmente elegir una fecha de corte, una familia exacta o hasta 50 códigos separados por coma. Conservar los ceros iniciales.
3. Pulsar **Ver plan y resultado**. Consultar el desglose por familia y los comparativos. Abrir **Participación por artículo** y **Cómo se calculó y verificó** para revisar denominadores, columnas y versiones.
4. En el chat de texto o voz del proyecto se puede pedir «Indicadores de ventas» o «Analiza ventas y rentabilidad por familia». El chat usa las fuentes seleccionadas y todo el período. Los filtros del formulario se aplican únicamente al enviar esa vista. Una condición libre fuera de las expresiones admitidas exige aclaración.

## Contrato analítico F3.1

| Indicador | Grano y fórmula | Control |
|---|---|---|
| Ventas netas | Suma del importe neto firmado de cada línea. Moneda única declarada | No se recalculan descuentos, impuestos ni devoluciones. Se conservan signos. Una clave de línea debe identificar exactamente una fila |
| Costo y beneficio bruto | Suma de costos extendidos por línea. Beneficio = ventas − costos | Solo una columna válida de costo de venta en la moneda de la línea. No se infiere desde precios, costo unitario ni maestro. Se usa la plantilla `finance.gross_margin` |
| Margen bruto | 100 × beneficio bruto / ventas. Se recalcula al nivel de artículo, familia y total | Plantilla `finance.gross_margin_pct`. No se promedian márgenes. Sin costo fiable se omiten costo, beneficio y margen con explicación |
| Participación general | 100 × venta del miembro / venta del período sin filtros de artículo ni familia | El corte temporal y el ámbito privado permanecen activos |
| Participación filtrada | 100 × venta del miembro / venta de la selección | Denominador calculado antes de paginar |
| Participación en la familia | 100 × venta del artículo / venta de su familia filtrada | Se usa el par familia y artículo. La clave completa de la relación puede incluir almacén. Una devolución puede provocar porcentajes negativos o superiores al 100 % |
| Variación mensual e interanual | Ventas del mes hasta el corte menos ventas al mismo día del mes anterior o del mismo mes del año previo | Para crecimiento se divide la diferencia por la base positiva y se multiplica por 100. Sin filas o con distinta cantidad de días se muestran los importes observados y se omite la comparación |

Los importes se convierten a centavos enteros. Se exige igualdad de conteos, claves, grupos e importes. Los porcentajes se concilian a seis decimales y se presentan conservando esa precisión. Una razón de base cero es nula. La interfaz utiliza un guion para indicadores no disponibles. Los filtros sin coincidencias no se sustituyen por resultados generales.

Sin corte explícito, el resumen abarca todo el historial y los comparativos utilizan como corte la fecha máxima de ventas antes de los filtros de dimensión. Con corte, el resumen también se restringe al mes hasta ese día. Se aceptan fechas nativas sin zona horaria o texto AAAA-MM-DD. No se presupone un mes cerrado, calendario fiscal ni integridad contable del historial. Si la fecha es ambigua y no se solicitó un corte, se conserva el resumen y se omiten los comparativos. Si se exigió un corte y no se puede aplicar, se detiene la consulta.

## Integración y protección de datos

| Punto de entrada | Comprobación |
|---|---|
| [Contrato](../backend/schemas/arex.py) y [ruta FastAPI](../backend/api/routes/arex.py) | `POST /api/v1/arex/chat/stream` con contexto de proyecto. `SalesOptions` solo admite `as_of`, `family` y `articles`. Se verifican empresa, identidad, acceso y capacidades antes y después, incluidos voz y filtros al solicitarlos |
| [Vista asistida](../backend/services/arex_agent/project_preview.py) | `read_project` resuelve la intención local y vuelve a validar la revisión antes de entregar cifras. El canal de proyecto no envía las fuentes al proveedor ni publica en Dashboard |
| [Análisis](../backend/services/arex_agent/sales_analysis.py) | `_mapping` reutiliza las correspondencias de F2. `_projection` verifica la relación N:1 y prepara columnas privadas con nombres fijos. Se distingue un cruce de lectura de una relación ya confirmada |
| [Catálogo](../backend/services/consolidation/analytics/catalog.py), [plantillas](../backend/services/consolidation/analytics/indicators.py) y [motor](../backend/services/consolidation/analytics/engine.py) | `_schema` compila y valida el catálogo. `run_query` construye el plan y ejecuta los tres alcances sin caché. `_reference` recorre las filas originales con un diccionario de claves completas, acumuladores enteros y ventanas calculadas por calendario. `_reconcile` y `_compare` bloquean divergencias antes de emitir datos |
| [Panel](../frontend/native/js/modules/consolidation-preview.js) y [ficha](../frontend/native/js/modules/consolidation-sales.js) | Formulario opcional, resultados por nivel y explicación mediante texto seguro. Cambiar un filtro invalida las cifras anteriores. El chat y el formulario comparten la ficha |

El control independiente interno comparte la lectura de importes y el mapeo de columnas con el motor. El contraste adicional con los Excel utiliza otra lectura, un cruce de pandas y fórmulas de referencia. Ambos controles comprueban el cálculo. La interpretación contable de las columnas sigue dependiendo de la fuente.

## Evidencia local del 23 de diciembre de 2026

Con FastAPI TestClient y una identidad simulada se creó un proyecto temporal y se importaron los cuatro Excel de ensayo 01 a 04 con ocho hojas. Se preparó y aprobó una copia temporal F2. La consulta directa y la de la copia coincidieron con la lectura independiente de las hojas Ventas y Articulos mediante openpyxl, pandas y Decimal. El cruce de referencia por Articulo_ID exigió muchos a uno. Hubo 288 líneas, seis claves, 282 repeticiones válidas y tres familias.

| Familia | Ventas DOP | Costos DOP | Beneficio bruto DOP | Margen |
|---|---:|---:|---:|---:|
| Encendido | 648.000,00 | 360.000,00 | 288.000,00 | 44,444444 % |
| Filtros | 2.612.400,00 | 1.609.920,00 | 1.002.480,00 | 38,373909 % |
| Frenos | 4.966.800,00 | 3.220.800,00 | 1.746.000,00 | 35,153419 % |
| **Total** | **8.227.200,00** | **5.190.720,00** | **3.036.480,00** | **36,907818 %** |

Desde el 1 al 22 de diciembre de 2025 se observaron 299.300,00 DOP en 12 líneas. Cada período de referencia tuvo también 12 líneas.

| Período de referencia | Ventas DOP | Diferencia DOP | Crecimiento |
|---|---:|---:|---:|
| 1 al 22 de noviembre de 2025 | 324.800,00 | −25.500,00 | −7,850985 % |
| 1 al 22 de diciembre de 2024 | 335.300,00 | −36.000,00 | −10,736654 % |

Con corte al 22 de diciembre de 2025 y artículos 000101, 000102 y 000201, el 000101 registró 30.000,00 DOP. Su participación fue 10,023388 % sobre 299.300,00 del período, 19,933555 % sobre 150.500,00 de la selección y 36,014406 % sobre 83.300,00 de Filtros. Los tres denominadores se contrastaron para cada artículo seleccionado.

Las huellas SHA-256 de los cuatro libros antes y después fueron idénticas. Las instantáneas de los proyectos de origen y copia permanecieron iguales. No se incorporaron libros ni credenciales al repositorio.

## Pruebas y límites

La [batería F3](../backend/tests/test_arex_sales_analysis.py) cubre el recorrido en Chromium con FastAPI local, texto, canal de voz simulado, protección entre empresas, revocación, claves compuestas, ceros iniciales, huérfanos, repetición de líneas, moneda mixta, costo incompleto, errores de precisión, fechas ambiguas, año bisiesto y base cero. Incluye discrepancias inducidas en conteos, beneficio, margen, participación, comparativos y paginación. Todas deben bloquear el informe.

| Ejecución aislada con credenciales desactivadas | Resultado |
|---|---|
| Python, backend/tests e infra/test_cloudflare.py | 537 aprobadas, incluidas las 20 específicas de F3. Tres omitidas y siete advertencias |
| Node, frontend/native/tests e infra/cloudflare.test.mjs e infra/proxy.test.mjs | 54 aprobadas |
| Total sin duplicar pruebas | **591 aprobadas, 0 fallidas y 3 omitidas** |

Las tres pruebas omitidas de [integración PostgreSQL](../backend/tests/test_consolidation_postgres_integration.py) requieren activación y usuarios autorizados. Las advertencias incluyen obsolescencia de TestClient y de unidades temporales de NumPy. No se verificaron PostgreSQL real, RLS desplegada, micrófono, proveedor de voz, carga máxima concurrente ni infraestructura en producción.

**Límites de la vista.** Una fuente de ventas y un maestro de artículos por consulta, una moneda, importes de hasta dos decimales y capacidad acotada a 250.000 filas por fuente, 100 familias y 500 pares familia y artículo en el maestro. Se aplican además los límites de memoria del grafo y de concurrencia del motor. Solo se admite un enlace directo seguro. Los límites son controles de admisión y no constituyen una garantía de rendimiento. El catálogo temporal no incorpora fórmulas libres ni sustituye las medidas personalizadas guardadas. Los resultados desaparecen al cambiar de contexto.

**Pendiente.** La persistencia de ejecuciones de F4 y la publicación de Dashboard de F5 quedan fuera de F3. No se ejecutaron migraciones, cambios de Supabase o RLS, despliegues, reinicios de producción, commits ni push. La etapa D permanece pendiente de autorización independiente.
