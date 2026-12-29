# AREX IA · F2 en desarrollo

**Modelo de ventas editable y preparación de una copia temporal** · 23 de diciembre de 2026

[Informe de auditoría](AREX_AUDITORIA_AUTOMATIZACION_IA.md) · [Antecedentes de F0 y F1](AREX_AUTONOMOUS_F0_F1_DESARROLLO.md)

## Cómo probar la copia

1. En **Consolidación de Datos**, elegir el proyecto de origen. Si se está editando el lienzo, terminar esa edición antes de cambiar de proyecto.
2. Abrir **Analizar con AREX**, revisar las fuentes y elegir **Preparar modelo de ventas**. Pulsar **Ver plan y resultado**. En el chat o en la conversación transcrita se puede pedir «AREX, prepara un modelo de ventas».
3. Revisar el hecho, las dimensiones, las claves PK y FK en su orden, el sentido de filtro, las filas, los importes por moneda, las reglas, las columnas que se limpiarán y las fuentes omitidas. La propuesta aún no crea un proyecto.
4. **Descargar plan JSON** conserva la receta y las referencias de control. El archivo contiene nombres, huellas y agregados empresariales. Tratarlo como información privada. No contiene muestras de registros ni es una copia de seguridad.
5. **Aprobar y abrir copia editable** crea un proyecto temporal separado y abre el Modelador de Datos. Solo en esa copia quedan activas las relaciones aprobadas. Se puede ajustar el lienzo, validar, editar, guardar el modelo y volver al proyecto de origen mediante el selector.
6. En **Calidad de Datos** seleccionar cada fuente de la copia y ejecutar las reglas. En **Transformaciones** se ofrecen las recetas de recorte de espacios que hubieran sido necesarias. La limpieza ya se aplicó al crear la copia. La receta es idempotente y queda disponible para inspección o repetición manual.

El borrador usa la duración de los proyectos temporales de AREX, 30 minutos de inactividad en el proceso actual. Guardar el modelo actualiza el lienzo del borrador. Conservar la copia tras reiniciar requeriría la acción ordinaria de guardar el proyecto. La IA no realiza ese guardado persistente ni publica información.

## Decisiones de alcance

- Se conserva el dominio de ventas de F1. La propuesta se construye con reglas deterministas y los servicios existentes. El proveedor no elige operaciones ni recibe las fuentes. La transcripción de voz real conserva el mecanismo de clave personal anterior.
- Se requiere una única tabla con venta neta, moneda y un identificador de línea único. Los importes se concilian en centavos, por código de moneda, sin conversión. Se rechazan importes no finitos, fuera del rango admitido o con más de dos decimales y las inconsistencias con Venta_Neta_RD.
- Se proponen relaciones directas desde ventas a maestros por claves de negocio reconocidas, de uno a cinco componentes. Se respeta el orden de una relación previa compatible. Se admite la declaración inversa 1:N y se representa como N:1 desde las ventas. El filtro se propaga del maestro al hecho. Solo se crean estrellas con una ruta por dimensión. Se excluyen otros hechos identificados y se señalan las fuentes sin clave compartida.
- Una referencia propuesta sin confirmar no reemplaza la comprobación semántica. Maestros competidores, claves redundantes o no inequívocas, enlaces rechazados o inactivos, rutas alternativas, tipos incompatibles, claves nulas, huérfanos, dimensiones duplicadas, 1:1 o N:N detienen la propuesta o requieren aclaración. Una aprobación no habilita combinaciones inseguras. La propuesta se puede volver a solicitar tras ajustar las fuentes o aclarar el modelo.
- La preparación automática se limita a recortar espacios exteriores de claves textuales en las copias. No se rellenan nulos ni se eliminan registros. No se alteran códigos con ceros iniciales. Se usa el grafo de transformación y se comprueban integridad, unicidad y correspondencia completa después de preparar los datos.
- Las tablas del borrador tienen IDs nuevos. Las relaciones y reglas se vuelven a vincular exclusivamente a esos IDs. La copia es una selección preparada del proyecto, no un clon de todas sus consultas, modelos, medidas ni archivos binarios. No incluye generación de calendario, modelos de varios hechos, pronósticos, orquestación persistente ni Dashboard automático.

## Controles y puntos de integración

| Componente | Verificación |
|---|---|
| [Preparación](../backend/services/arex_agent/working_copy.py) | Copias profundas usando execute_pipeline, huellas semánticas antes y después, validate_key_relationship, diagnose_join y comprobación independiente de filas e importes con cruce muchos a uno. analyze_quality exige que pasen las reglas |
| [Vista del proyecto](../backend/services/arex_agent/project_preview.py) | Mismos datos seleccionados, revisión y ámbito para botón, chat y voz. El plan identifica entradas, resultados, recetas, reglas y controles. La huella del plan incluye actor y empresa |
| [Acción de aprobación](../backend/api/routes/arex.py) | POST /api/v1/arex/project-drafts, independiente del proveedor. Requiere aprobación, referencia del proyecto, empresa y huella de plan. Comprueba escritura y capacidades de consulta, adición y edición. Recalcula en servidor antes de crear la copia |
| [Proyectos](../backend/services/consolidation/projects.py) | Registro completo del borrador bajo el bloqueo de proyectos tras validar versión y cuotas. La misma aprobación recupera la copia existente mientras permanezca en el registro local. No hay promesa de idempotencia distribuida |
| [Calidad](../backend/services/consolidation/transforms.py) | Unicidad y correspondencia referencial por tupla completa. Los nulos se comprueban con reglas obligatorias independientes. Las referencias simples conservan el contrato target_column y las compuestas usan target_columns |
| [Relaciones](../backend/services/consolidation/relationships.py) y [motor](../backend/services/consolidation/analytics/engine.py) | Las repeticiones en el lado muchos esperado no se marcan como riesgo por sí solas. En 1:1 single la búsqueda del motor respeta el sentido de propagación acordado con el Modelador. El borrador de ventas sigue exigiendo muchos a uno |
| [Panel](../frontend/native/js/modules/consolidation-preview.js) y [Modelador](../frontend/native/js/modules/consolidation.js) | Ficha compartida con el chat, descarga, aprobación y apertura mediante el selector y arrangeModel. No se sobrescribe el lienzo del proyecto de origen |

## Resultados observados en desarrollo

La prueba de importación local empleó FastAPI TestClient, un usuario simulado y los cuatro libros de ensayo 01 a 04, con ocho hojas y sin credenciales. El borrador propuso las tablas siguientes.

| Tabla | Clasificación | Filas |
|---|---|---:|
| Ventas | Hecho | 288 |
| Artículos | Dimensión | 6 |
| Clientes | Dimensión | 8 |
| Vendedores | Dimensión | 4 |
| Almacenes | Dimensión | 2 |

Se conservaron los **8.227.200,00 DOP**. Quedaron fuera Inventario y Compras por su grano diferente y Proveedores por carecer de vínculo directo con las ventas. Pasaron 18 reglas. La validación del Modelador registró cuatro relaciones confirmadas, cero errores, cero advertencias, cero tablas desconectadas y una recomendación. Los servicios de fuentes, catálogo, relaciones, modelo, pipelines y reglas respondieron HTTP 200. La instantánea del proyecto original coincidió antes y después.

La [regresión específica](../backend/tests/test_arex_working_copy.py) incluye una clave de artículo y almacén, con nombres de destino distintos y un código con espacios y ceros iniciales. Se comprobaron los importes separados de 8,25 USD y 34,75 DOP, una combinación ausente aunque ambos valores existan por separado, una tupla duplicada y la igualdad de las huellas originales incluso tras editar los datos de prueba de la copia. Chromium comprobó la aprobación, apertura, edición y guardado del modelo temporal y el regreso al proyecto original.

Se repitió el recorrido con detección previa de relaciones. Hubo sugerencias N:N hacia las tablas de hechos omitidas. Ninguna se activó ni se materializó. El Modelador volvió a informar cuatro relaciones confirmadas, cero errores y cero advertencias. El manifiesto de entrada se conservó también en este escenario.

| Pruebas | Resultado |
|---|---|
| F2 específica, incluida en Python | 15 aprobadas |
| Asistente F0, F1 y F2, incluidas en Python | 32 aprobadas |
| Python, backend e infraestructura | 517 aprobadas, 3 omitidas, 7 advertencias en 101,07 s |
| Node, interfaz e infraestructura | 54 aprobadas |
| Total sin contar dos veces las pruebas específicas | 571 aprobadas |

Para repetir el conjunto específico desde la raíz de la aplicación en un entorno aislado se usó `python -B -m pytest -p no:cacheprovider -q backend/tests/test_arex_working_copy.py backend/tests/test_arex_project_preview.py`. La regresión global usó el [entorno local sin credenciales](AREX_EVIDENCIA_AUTOMATIZACION_IA.md). El navegador usó TestClient sin conexión a la red externa. El control de acceso cubrió empresa distinta, otro propietario, permiso de creación deshabilitado y revocación antes del alta. También se probaron plan alterado, fallo por memoria, caducidad de revisión, repetición de una aprobación y bloqueo de propuestas inseguras.

**Límites de verificación.** Las tres pruebas de integración PostgreSQL de test_consolidation_postgres_integration.py requieren habilitación y usuarios de prueba autorizados. Se mantuvieron desactivadas. La identidad, membresía y voces del laboratorio se simularon. No se certificaron RLS reales, proveedor de voz, persistencia tras reinicio ni coordinación entre réplicas. El recorrido F2 del navegador se hizo con el botón y se comprobó el canal de voz simulado con la prueba de F1.

No se ejecutaron migraciones, cambios de Supabase, despliegues, reinicios de producción, commits ni push. La etapa D continúa pendiente de autorización independiente. La fase F3 queda fuera de esta entrega.
