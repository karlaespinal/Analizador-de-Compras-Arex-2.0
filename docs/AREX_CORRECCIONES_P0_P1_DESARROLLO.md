# AREX · Correcciones P0 y P1 en desarrollo

23 de diciembre de 2026 · [Auditoría de referencia](AREX_AUDITORIA_INTEGRAL_MOTOR_ANALITICO.md)

**P0 D resuelto en desarrollo para los cuatro libros originales.** El mismo guardado que devolvía HTTP 422 devuelve 200 y modo persistente. Se comprobó la recuperación en dos reinicios con nueva autenticación. El diagnóstico histórico de Supabase y la paridad del entorno desplegado siguen abiertos.

## Alcance y resultados

| Hallazgo | Cambio y prueba | Estado |
|---|---|---|
| D · Persistencia | `backend/services/consolidation/storage.py` registra en el manifiesto de columnas de tipo objeto si contenían `Timestamp` y `NaT`. Restaura esos tipos antes de comprobar la huella semántica. Conserva la lectura de manifiestos anteriores. Un cambio de precisión real sigue provocando 422 con fuente y columnas. | Verificado con los cuatro XLSX |
| A · Supabase | `backend/services/arex_agent/storage.py`, `backend/main.py` y `frontend/native/js/services/api-client.js` correlacionan las solicitudes de Consolidación mediante `X-AREX-Request-ID`. Los errores del controlador registran etapa, duración, clase y SQLSTATE disponible. Se distinguen permisos (403), conflicto (409), conexión, esquema, cancelación y saturación (503). | Diagnóstico probado con excepciones simuladas. Incidente original pendiente de evidencia |
| B y E · Relaciones | `backend/api/routes/consolidation.py` separa validación de configuración. `backend/services/consolidation/projects.py` mantiene dirección y decisión al volver a detectar. `backend/schemas/consolidation.py` adapta los siete ceros manuales antiguos en la respuesta, sin reescribir los proyectos. `consolidation.js` indica que la puntuación automática no se evaluó. | Verificado en API y navegador. Un cero automático sigue siendo cero |
| F · Participación | `backend/schemas/consolidation_analytics.py`, `backend/services/consolidation/analytics/engine.py` y `consolidation-analytics.js` calculan porcentajes sobre una medida seleccionada antes de limitar la vista. | Verificado con filtros, grupos, subtotales, medidas no aditivas, dos hechos, devoluciones y total cero |
| G · Resultados y exportación | `backend/services/consolidation/exports.py`, rutas de Consolidación y cliente nativo descargan la consulta tabular completa y las fuentes originales o derivadas disponibles en el proyecto. Las celdas de texto se escriben como texto literal. Se conserva la consulta ejecutada y se comprueba la revisión. | Verificado en API y Chromium |
| H · Privacidad y paquete | `backend/main.py` restringe el servidor de archivos públicos. Los recursos de pruebas quedan fuera de las rutas públicas. La lista de inclusión de Docker ya excluía pruebas. El laboratorio desechable instaló las 16 migraciones locales. | Parcial. Pendiente conciliar el paquete de entrega y la configuración real de producción |

## Cómo se comprobó la persistencia

1. Con un usuario temporal autenticado en Supabase local, crear un proyecto e importar directamente los libros de prueba 01 Ventas, 02 Maestros, 03 Inventario y 04 Compras. Seleccionar las ocho hojas con encabezado en la primera fila. No convertir fechas a texto. Los fallos anteriores se localizaron en Ventas.Fecha, Inventario.Fecha_Corte y Compras.Fecha_Orden y Fecha_Estimada_Llegada.
2. Detectar relaciones (17 sugerencias). En la propuesta de artículo, cambiar la dirección a `none`, validar, volver a detectar y confirmar. Retirar esa propuesta del proyecto temporal y crear la relación manual Ventas.Articulo_ID → Articulos.Articulo_ID, N:1, unidireccional. Validar y confirmar. Se obtuvieron 288 coincidencias sobre 288, seis claves, cero nulos y cero repeticiones en destino. Las 282 repeticiones del lado muchos son válidas. El texto de aviso queda en P2 C.
3. Guardar, revalidar y confirmar en modo persistente. Exportar cada fuente, reiniciar solo el servidor FastAPI de prueba, volver a autenticarse y comparar las ocho tablas por identificador y celda. Coincidieron todas. El proyecto conserva tablas de datos y metadatos. La comparación no cubre estilos, macros ni identidad binaria de los libros de entrada.
4. Guardar el modelo con dos tablas, comprobar una conexión en el lienzo maximizado y ejecutar una transformación de limpieza de Articulo_ID. Registrar dimensiones y medidas. Comparar los grupos con pandas leyendo directamente las ventas originales.
5. Descargar consulta, detalle y derivada. Intentar acceso desde la segunda empresa (404 para proyecto y descargas) y exportar con revisión obsoleta (409). Repetir el reinicio y la autenticación. Coincidieron las nueve tablas exportadas, se recuperaron las dos tablas del modelo, el estado confirmado y los totales. Los recursos creados por el ensayo se limpiaron al finalizar.

| Artículo | Venta neta RD$ | Participación general |
|---|---:|---:|
| 000101 | 720.000 | 8,75146 % |
| 000102 | 920.400 | 11,18728 % |
| 000103 | 972.000 | 11,81447 % |
| 000201 | 1.612.800 | 19,60327 % |
| 000202 | 3.354.000 | 40,76721 % |
| 000301 | 648.000 | 7,87631 % |
| **Total** | **8.227.200** | **100 %** |

Costo de ventas de RD$ 5.190.720 y margen bruto de RD$ 3.036.480. El promedio por venta es RD$ 28.566,67, el mínimo RD$ 11.250 y el máximo RD$ 94.600. Las seis sumas coinciden con pandas. La tabla redondea porcentajes a cinco decimales.

## Decisiones de cálculo y uso

- El porcentaje se entrega en escala 0 a 100 con seis decimales. Los valores negativos son posibles. Un denominador nulo o cero deja el resultado vacío.
- **General** elimina filtros de dimensión y navegación, conserva el contexto temporal explícito y el ámbito autorizado. Un filtro ordinario sobre una dimensión de fecha también se elimina. Para mantener el período se debe usar el contexto temporal.
- **Filtrado** usa el total de la selección completa. Para 000101 filtrado se obtuvo 100 % frente a 8,751459 % general.
- **Grupo padre** usa las dimensiones anteriores en el orden de agrupación, con los filtros vigentes. El nivel superior usa el total filtrado. Los subtotales recalculan la medida. Las ventanas móviles quedan fuera de este cálculo.
- Desde Análisis de Datos o Resultados se puede exportar la última consulta disponible en la vista. `POST /api/v1/consolidation/projects/{project_id}/analytics/export?expected_revision=…` vuelve a ejecutar la consulta dentro de la empresa activa. El XLSX contiene los grupos y una hoja de totales. Una página de una fila con desplazamiento de una fila produjo los seis grupos. Los límites siguen activos y una revisión obsoleta exige repetir la consulta.
- `GET /api/v1/consolidation/projects/{project_id}/sources/{source_id}/export` descarga una fuente, incluidas las salidas de transformación publicadas en el proyecto. Se comprobaron 288 ventas más la cabecera, fechas y códigos con ceros iniciales. El navegador ejecutó el módulo nativo con sesión local autenticada. La prueba separada de la interfaz de privacidad simuló las sesiones y el cambio de usuario.

## Pruebas y límites

| Ejecución | Resultado |
|---|---|
| Selección ampliada de pytest de Consolidación, AREX, analítica, privacidad, seguridad y rutas públicas | 314 aprobadas. Tres de PostgreSQL omitidas por configuración en esta ejecución y una advertencia de obsolescencia de TestClient |
| `backend/tests/test_consolidation_postgres_integration.py` con identidades del entorno de pruebas | Las tres aprobadas por separado. Se comprobó recuperación, RLS, aislamiento, atomicidad y catálogo |
| `backend/tests/privacy_local_lab.py` | Tres pruebas aprobadas en instalación limpia local con Auth, JWT, PostgREST, RLS y FastAPI |
| `node --test` sobre los archivos `frontend/native/tests/consolidation-*.test.mjs` | 32 aprobadas |
| Flujo autenticado con los XLSX originales, API local, pandas, openpyxl y Chromium | Dos reinicios con recuperación íntegra de las tablas y comprobación de descargas |
| `git diff --check` | Sin errores |

Las regresiones reutilizables se encuentran en `backend/tests/test_consolidation_storage.py`, `test_consolidation.py`, `test_consolidation_analytics.py` y `test_public_entrypoint.py`. El ensayo de los libros originales se ejecutó por separado en el laboratorio con archivos externos al repositorio. No se incorporaron esos archivos ni credenciales a las pruebas.

**Antes de promover una versión**, comprobar que el paquete incluya el nuevo módulo de exportación y los archivos de privacidad ya existentes sin seguimiento, incluidas las migraciones 20261222000100 y 20261222000200. Comparar el historial aplicado y la configuración del hook con el entorno autorizado. Comprobar también sesión vencida, cambio de empresa y ausencia de perfiles del navegador en el artefacto final. No se ha construido ni desplegado una versión de producción.

**Si reaparece el error de Supabase**, conservar hora, acción, estado HTTP y referencia de solicitud. Correlacionar la ruta con la etapa y el SQLSTATE en los registros internos, sin copiar tokens, cadenas de conexión ni datos de usuario. Sin la solicitud histórica no se puede atribuir el incidente original a una migración, un permiso o la conexión. El rechazo 422 de las fechas sí se reprodujo de forma independiente.

No se modificó producción ni se deshabilitó RLS. No se incorporaron dependencias ni migraciones nuevas para estas correcciones. No se hizo commit ni publicación.
