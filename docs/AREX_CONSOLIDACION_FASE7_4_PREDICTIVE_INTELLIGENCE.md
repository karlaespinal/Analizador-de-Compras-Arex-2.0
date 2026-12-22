# AREX Predictive Intelligence · Fase 7.4

## Alcance y auditoría inicial

La entrada tradicional continúa en Dashboard → Ventas, con Excel importado mediante Datos Lineal o un dataset activo. La entrada nueva está en Dashboard → Origen del análisis → Forecasting · modelo publicado. Consume un hecho de ventas o un derivado compatible publicado. La interfaz nativa utiliza las tablas, el gráfico SVG y los estilos de AREX. La vista Streamlit conserva su motor mensual tradicional.

Antes de cambiar el código se revisaron core/forecasting.py, backend/services/forecasting.py, los contratos y rutas, la preparación en Datos Lineal, las publicaciones de Consolidación y MDM, el catálogo y las relaciones del Engine, la selección de Dashboard y la entrada de demanda de Proyectado. El algoritmo existente acepta vectores finitos sin negativos. El servicio clásico utiliza transacciones agregadas por mes o columnas M, niveles por producto, familia y marca, ventanas de 3, 6 o 12 y horizontes de 1 a 3 pasos mensuales. Su caché LRU admite 128 entradas por proceso con usuario, dataset, revisión, selección, método y parámetros en la clave. El backtest clásico evalúa un paso con hasta 12 orígenes, MAE, WAPE, sesgo relativo y dispersión. Su banda usa 1,96 veces la desviación del error multiplicada por la raíz del paso. Esta aproximación se conserva solo para la ruta clásica.

Las 81 pruebas Python de 7.3 eran una selección. Las 40 de Node correspondían a frontend/native/tests. La línea base global de 7.4 incluyó backend/tests, tests, frontend/native/tests e infra. Python registró 740 aprobadas, cuatro fallos y tres omitidas. Node registró 47 aprobadas. Los fallos previos se reprodujeron individualmente. Se corrigió la incorporación de roles vacíos de publicación al mapeo clásico, la limpieza por identificador de importación si cambia la empresa durante la carga, el inicio diferido del panel cerrado de Streamlit y el sondeo de SQL solo con fuente y pestaña activas. No se añadieron herramientas del asistente.

## Arquitectura y contratos

- PredictiveRequest identifica modelo, versión, hash SHA-256, fuente, layout, frecuencia, fecha de corte, nivel, unidad, almacenes, selección, mapeo, métrica, ventana y horizonte. El contrato Pydantic no acepta claves adicionales.
- predictive_context.py reutiliza consumable_model y la lectura verificada de Registry empleada por Procurement. Se comprueba la publicación inmutable de ese ámbito. La relación opcional usa la ruta inequívoca del Analytical Engine, de un paso, confirmada y orientada hacia una dimensión única. Los joins se validan muchos a uno. No se juntan varios hechos de ventas ni se infieren relaciones. Los Golden Records requieren evidencia de dominio publicado, estado activo y clave única. Un catálogo con identidad declarada exige aprobación y correspondencia uno a uno. Los códigos textuales preservan ceros y prefijos.
- predictive_evaluation.py prepara ventanas temporales, aplica selección y llama a los estimadores de core/forecasting.py. El modo extendido usa hasta 90 pasos. El valor predeterminado sigue validando 1 a 3. NumPy y pandas ya eran dependencias del motor.
- predictive_registry.py persiste las ejecuciones y comprueba la compatibilidad antes de entregar la tasa de demanda a procurement_context.py. El cálculo numérico ocurre en el backend. No hay LLM en la ejecución ni en la recomendación.
- El navegador reutiliza GET /api/v1/projected/published-models y sus rutas de versiones. En /api/v1/dashboard/forecast/predictive se ofrecen GET context con model_id, version, source_id y snapshot, POST preview, POST runs con confirmed=true, GET runs por modelo y versión con offset y GET runs/{run_id}. Todas requieren autenticación. Se envía X-AREX-Company para contexto empresarial. El mapeo de una ejecución se puede recuperar desde el registro de esa versión. La vista previa por sí sola no lo guarda.

## Preparación, calidad y granularidad

El mapeo utiliza nombres compatibles y tipos del manifiesto. Las dimensiones y medidas simples SUM aportan evidencia. El analista elige cada columna y confirma la unidad física. No se ejecutan expresiones arbitrarias. Se rechazan etiquetas monetarias reconocibles, monedas o formatos incompatibles en medidas vinculadas y unidades heterogéneas. La semántica de una columna sin metadatos debe confirmarla el responsable.

| Entrada | Campos y reglas |
| --- | --- |
| transactions | codigo, fecha ISO y cantidad. Un ID único de línea permite identificar duplicados. Sin ID se bloquean filas idénticas y se informa la limitación. |
| periods | Los mismos campos con un saldo de venta único por artículo, almacén y período. |
| wide | codigo y columnas mensuales M12…M1. M1 corresponde al mes del corte y los índices intermedios ausentes quedan sin dato. |
| Opcionales | devolucion positiva separada o devoluciones firmadas en cantidades, inventario histórico, unidad, almacen, maestro, identidad, descripcion, cliente, vendedor, zona y evento. El calendario publicado se expone como metadato. |
| Nivel | codigo, familia, marca, categoria, proveedor o almacen. Los atributos deben estar materializados o proceder de una dimensión válida. Un proveedor ambiguo por artículo bloquea la agrupación. |

Las fechas se alinean en UTC. Frecuencias D, W-SUN y M. El corte debe coincidir con fin de período. La extracción excluye fechas posteriores. Los datos se ordenan mediante un calendario denso desde la primera observación hasta el cierre. La suma de un período con alguna cantidad nula queda desconocida. La ausencia de un período no genera un cero. Las ventas cero se conservan. Una devolución reduce el neto. Un neto negativo, la posible censura por existencias no positivas o el histórico insuficiente impiden estimar esa serie. Sin disponibilidad completa, las ventas se presentan como aproximación a la demanda. El cierre de calendario no prueba que la captura esté completa. La cobertura intraperíodo, el alta de artículos y la composición histórica de una categoría requieren información de origen.

Cada serie agregada se pronostica directamente después de sumar observaciones. No se suman pronósticos hijos ni se declara reconciliación jerárquica. La matriz temporal distingue períodos observados de estimados. El gráfico limita la historia visible a los últimos 36 puntos. El registro conserva el vector agregado completo. El filtro de series de la matriz opera sobre las series acotadas de la ejecución.

## Biblioteca y reglas estadísticas

| Método | Estimador y elegibilidad |
| --- | --- |
| naive | Última observación repetida. Referencia inicial y primera opción en empates. |
| SMA y WMA | Media aritmética o pesos lineales de 1 a n normalizados sobre hasta 3, 6 o 12 observaciones. |
| SES | Nivel exponencial. Alfa elegido por suma de errores cuadrados en una rejilla de 0,01 a 0,99. |
| Holt | Nivel más tendencia amortiguada, buscando alfa, beta y phi. Al menos seis observaciones iniciales y sin intermitencia demostrada. |
| Estacional ingenuo | Repite el último ciclo si hay evidencia estacional en el entrenamiento inicial. |
| Holt-Winters | Variante aditiva ya existente, solo mensual con mínimo dos ciclos y evidencia estacional. |
| Croston y SBA | Para demanda intermitente, suavizan tamaños e intervalos con alfa 0,1. SBA multiplica la tasa por 1 − alfa/2. |

ARIMA, SARIMA, Prophet, Random Forest y XGBoost no se encontraron como estimadores operativos del motor. No se incorporaron dependencias nuevas ni se atribuye a esos modelos un desempeño no medido. Los estimadores de nivel y tendencia existentes acotan las predicciones negativas a cero. No se corrigen silenciosamente las observaciones negativas.

La clasificación descriptiva requiere seis períodos. La intermitencia exige al menos 30 % de ceros y dos observaciones positivas. Se busca autocorrelación de residuos tras quitar una tendencia lineal, con ciclos de 7 días, 52 semanas o 12 meses, dos ciclos completos, dispersión residual superior al 5 % de la media y correlación al menos 0,65. Se priorizan intermitencia, estacionalidad y variación alta (coeficiente superior a 1). La tendencia requiere cambio lineal superior al 25 % de la media y dispersión residual inferior a 65 % de la original. Con coeficiente inferior a 0,25 se clasifica estable, y en el resto irregular. Son heurísticas descriptivas, no pruebas de significación. La elegibilidad utiliza únicamente el entrenamiento del primer origen. Se avisa sobre extremos más allá de tres rangos intercuartílicos, salto reciente, WAPE superior al 40 % y sesgo del mismo signo. No se eliminan extremos.

## Evaluación e incertidumbre

El motor reserva para prueba el último origen que permite observar el horizonte completo. Compara todos los métodos en los mismos tres a seis orígenes anteriores, con entrenamiento creciente y sin observaciones del objetivo. Pueden solaparse los objetivos de selección entre sí. El conjunto final no decide el ganador ni sus hiperparámetros. Cada modelo ajusta sus parámetros de nuevo en cada prefijo. Tras medir la prueba reservada se vuelve a ajustar el método elegido con el histórico disponible al corte. Un cambio en los datos reservados puede cambiar la estimación futura, pero no la selección.

Para e = estimado − real, ambos acumulados del horizonte, MAE es la media de |e|, RMSE la raíz de la media de e², WAPE es 100 Σ|e|/Σreal, sesgo es la media de e y error acumulado es Σe. La columna MASE usa una adaptación a totales, dividiendo el error absoluto de cada origen por la media de diferencias absolutas consecutivas del entrenamiento multiplicada por la suma de fracciones del horizonte. No es MASE estacional estándar. Con denominador cero la métrica no se publica. Si el usuario eligió WAPE y queda indefinido se abstiene hasta elegir otra métrica. No se usa MAPE. Los empates numéricos favorecen el método más sencillo según el orden de evaluación.

Los horizontes son 30, 60 y 90 días desde el día posterior al cierre. Un período parcial aporta días incluidos / días reales del período por su estimación. Se aplica la misma convención a los objetivos históricos. Es una hipótesis uniforme dentro del período. Por ejemplo, a partir de febrero de 2026, 60 días incluyen febrero, marzo y un día de abril. No equivalen siempre a dos meses. La última columna de la matriz puede representar un período parcial.

Si hay historia suficiente se separan nueve orígenes de calibración sin solapamiento después de la selección y antes de la prueba. Se usa el cuantil corregido de residuos absolutos acumulados de rango ceil(10 × 0,9) = 9. Se guarda el intervalo central ampliado por ese radio con piso cero, y si cubrió la única prueba reservada. El 90 % es un objetivo nominal. Dependencia temporal y cambios de régimen pueden alterar la cobertura real. Si no se puede calibrar se omite el intervalo. Los factores elegidos manualmente representan escenarios. No son probabilidades ni límites estadísticos.

## Consumo responsable en Proyectado

1. Generar y guardar un pronóstico por código en el Dashboard. Revisar la calidad y la prueba reservada.
2. Abrir Proyectado, elegir el mismo modelo, versión y la fuente de inventario. Configurar unidad, corte y selección de almacenes. Elegir pronóstico de esta versión ofrece ejecuciones completas por artículo. No se restaura automáticamente la decisión de usarlo.
3. Revisar diagnóstico y confirmar la sustitución. El servidor verifica en validación y cálculo el usuario, ámbito, estado de la publicación, versión, hash, calidad de todas las series, clave maestra si existe, conjunto exacto de códigos, unidad, almacenes seleccionados y observados por código, corte, frecuencia y horizonte. Los saldos deben ser únicos por artículo. Se exige que el horizonte cubra 30 días más el mayor plazo efectivo. Esto excluye un horizonte de 30 días si hay un plazo positivo. Una versión antigua sigue siendo seleccionable con advertencia. No se usa por defecto una nueva versión.
4. La entrada mensual equivalente es el total estimado multiplicado por 30 y dividido entre los días del horizonte. El factor manual positivo de Proyectado se aplica una sola vez a esa tasa. No se suman demanda histórica y estimada. No se introduce un límite superior estadístico como colchón adicional. Se preservan la variabilidad y efectividad del histórico disponible, ABC, stock, tránsito, saldos abiertos, límites, política de seguridad y reglas de redondeo. Si solo se proporciona la estimación, el motor clásico no tiene desviación muestral de ventas, efectividad histórica ni evidencia suficiente para interpretar ABC por ventas. Para conservar esas señales conviene mapear el histórico también.
5. Guardar revisiones independientes de la base histórica, el pronóstico y el escenario manual. Comparar por código la demanda, stock, disponibilidad, cobertura proyectada, necesidad, sugerido, final y, con costos positivos y moneda común, inversión final. La comparación predictiva exige mismo modelo, unidad, fecha y almacenes. La revisión no confirma ninguna transacción comercial.

La conversión de horizonte a tasa mensual supone reparto medio. No simula llegadas intraperíodo ni ajusta el plazo del proveedor. El registro de planificación mantiene run_id, fuente, horizonte, frecuencia, corte, método, factor y cantidades. Los valores de la predicción y las claves no se editan con el editor de detalle vinculado. Para cambiar el alcance se requiere recalcular.

## Persistencia y seguridad

La migración supabase/migrations/20261221000400_predictive_runs.sql añade arex_agent.predictive_runs. RLS exige actor, ámbito y acceso vigente. Solo personal, administrador de empresa o analista pueden insertar. El rol runtime tiene SELECT e INSERT, sin actualización o borrado. La FK compuesta y la política comprueban la publicación, el propietario del modelo y el hash. El plan pertenece al analista en su empresa o ámbito personal. El servicio vuelve a comprobar la publicación al recuperar o consumir. Un modelo archivado impide nuevos consumos. La eliminación del modelo o propietario elimina sus ejecuciones por cascada.

Se guarda el contrato, la procedencia, serie observada agregada, fechas, parámetros, diagnósticos, errores por origen, método seleccionado, prueba reservada y resultados. No se guardan tablas transaccionales completas. Una ejecución puede quedar lista, parcial o abstenerse. Los fallos operativos no crean un pronóstico utilizable. Se guarda el ID inmutable en vez de sobrescribir versiones. Sin caché predictiva global compartida. Las listas devuelven 25 cabeceras por página.

## Límites de ejecución y rendimiento

Máximo 20 series por ejecución, 730 períodos por serie, 90 días y seis orígenes de selección, con hasta nueve orígenes adicionales para calibración. Los candidatos son secuenciales. El presupuesto cooperativo de 25 s se comprueba entre ajustes. No interrumpe una operación nativa en curso ni garantiza el tiempo de lectura o escritura. Se reutiliza el semáforo de Analytical Engine. Los artefactos se validan completos antes de proyectar. Se mantienen 250 000 filas y 500 columnas por fuente y hasta 128 MiB de entrada combinada. El JSON persistido admite 2 MiB. La matriz se construye con resultados acotados. No hay trabajo masivo en segundo plano, cola distribuida ni cancelación en el servidor. Si se excede el límite hay que elegir un lote menor.

Mediciones de python -m backend.tests.predictive_benchmark. Una ejecución por tamaño de catálogo, 36 observaciones mensuales crecientes por artículo y horizonte de 60 días. Tiempos en ms. El pico de memoria se obtuvo en otra preparación con tracemalloc y solo incluye asignaciones observables por Python, no RSS, memoria nativa ni el entrenamiento completo.

| Series | Preparación | Backtest | Ajuste y predicción | Aplicación de horizonte | Total local | Pico preparación (bytes) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 13,82 | 23,84 | 2,32 | 0,02 | 44,58 | 62 698 |
| 5 | 18,58 | 131,73 | 11,01 | 0,08 | 174,76 | 101 228 |
| 20 | 100,17 | 586,55 | 56,64 | 0,37 | 819,22 | 247 973 |

En la certificación local de dos artículos y 12 meses, preparación con lectura 161,03 ms, escritura 24,26 ms y recuperación HTTP autenticada después de reiniciar 194,98 ms. El primer artículo consumió 6,80 ms de backtest y 0,52 ms de ajuste y generación final. No son percentiles ni una certificación de concurrencia o capacidad productiva.

## Validación y resultados observados

Desde la raíz de analizador_compra se utilizó el entorno local backend/tests/.venv-duckdb-eval con PYTHON_DOTENV_DISABLED=1. El preflight de 7.2 se mantuvo activo. Se usó el pipe local de Docker Desktop y exclusivamente Auth en 127.0.0.1 puerto 54321, PostgreSQL en 54322 y FastAPI en 18011. Chromium solo permite el origen de FastAPI durante el escenario. Se bloquean service workers y la configuración externa. El caso autenticado monta los módulos nativos en una página local mínima con token de Supabase Auth sintético. No recorre el formulario completo de acceso.

| Suite | Resultado |
| --- | --- |
| python -m pytest backend/tests tests -q | 765 aprobadas, 66 subpruebas, 3 PostgreSQL omitidas por activación explícita, 16 advertencias. 140,12 s |
| node --test frontend/native/tests/*.test.mjs infra/*.test.mjs | 48 aprobadas, 616 ms |
| Selección Forecasting, predictivo, Proyectado, equivalencias y preflight | 122 aprobadas, 17,91 s. Se solapa con la suite global |
| python -m backend.tests.predictive_local_certification | PostgreSQL aislado, reinicio de Uvicorn y Chromium aprobados. Las tres pruebas opt-in de Consolidación se ejecutaron aparte dentro del escenario y pasaron en 7,18 s |

Se crearon usuario, login limitado, dos empresas nuevas, proyecto y dos versiones sintéticas. Se comprobó la denegación de otra empresa sin membresía y, después de añadir una membresía solo sobre la segunda empresa temporal, la invisibilidad de la ejecución del primer ámbito. Se comprobaron el hash original tras publicar otra versión, recuperación idéntica tras reinicio, relación confirmada de familia, agregado directo por marca, ausencia de confirmación, rechazo por versión, unidad, plazo, corte y nivel incompatibles y paso al cálculo de Proyectado. La selección y generación del pronóstico y el ajuste y guardado de Proyectado se probaron en Chromium. El enlace entre pronóstico y cálculo se verificó por API autenticada. La limpieza del laboratorio eliminó únicamente sus recursos sintéticos. La tabla y políticas locales permanecen instaladas.

Caso de control. Unidades mensuales constantes de 31 con corte 31 de enero de 2026. El horizonte de 60 días acumula 31 + 31 + 31/30 = 63,0333 unidades. La entrada mensual equivalente es 31,5167. Con stock 5, plazo 7, mínimo de compra 40 y múltiplo 6, el motor sugiere 42. Con factor manual 1,5 sugiere 60. Se validaron los dos resultados conservando stock y demanda base 30.

Errores observados en series sintéticas independientes, con origen reservado en diciembre de 2025 y horizonte de 60 días. Se usaron 36 meses salvo el patrón estacional de 48. El error reservado es estimado menos real, en unidades acumuladas.

| Caso | Método | MAE de selección | WAPE de selección | Error reservado |
| --- | --- | ---: | ---: | ---: |
| Constante de 31 | naive | 0 | 0 % | 0 |
| Creciente de 1 a 36 | Holt | 0,0885 | 0,1455 % | −0,0867 |
| Decreciente de 36 a 1 | Holt | 0,0885 | 0,7505 % | +0,0867 |
| Patrón de 12 meses repetido | Ingenuo estacional | 0 | 0 % | 0 |
| Patrón 2, 0, 0 repetido | Ingenuo estacional | 0 | 0 % | 0 |
| 35 meses de 12 y salto final a 500 | naive | 0 | 0 % | −456,5161 |

El salto final ilustra el riesgo de decidir solo por la precisión histórica. El error de selección puede ser nulo y el futuro muy distinto. Los datos sintéticos permiten comprobar aritmética, separación temporal y reproducibilidad. No permiten certificar precisión de demanda empresarial.

## Contratos previstos para AREX IA

Diseño solamente. Ninguna herramienta nueva del asistente queda activada.

| Consulta futura | Entrada controlada | Salida |
| --- | --- | --- |
| Listar y recuperar pronósticos | Modelo, versión, ejecución y página | Metadatos autorizados, estado y procedencia |
| Explicar serie | Ejecución y clave | Tendencia observada, reglas de clasificación, estacionalidad y alertas |
| Interpretar errores | Ejecución, clave y métrica | Horizonte, orígenes, baselines, calibración y prueba reservada |
| Visualizar | Ejecución, filtro y nivel | Matriz y puntos históricos y estimados diferenciados |
| Comparar abastecimiento | IDs de plan y revisiones | Diferencias verificadas por artículo, unidad y moneda |
| Preparar propuesta | Ejecución, corte, stock autorizado y parámetros | Vista previa, incompatibilidades y borrador pendiente de decisión |

Cada herramienta deberá resolver actor y empresa en servidor, revalidar instantánea y permisos, respetar límites y devolver resultados del motor estadístico. La aceptación requiere confirmación humana independiente y revisión vigente. No se delegan cálculos al lenguaje generativo. Sin SQL libre ni emisión de órdenes.

## Pendientes

- Sin reconciliación jerárquica, sumas de pronósticos individuales, regresores externos, modelado de promociones o estimación de demanda perdida. Los campos opcionales de contexto no entrenan regresores.
- Relaciones de dimensión directas y validadas. Se necesita un resultado derivado publicado para granos complejos o varios saltos. La unidad declarada manualmente no sustituye metadatos de negocio verificados.
- No se puede inferir completitud intraperíodo, identidad o disponibilidad real donde falte evidencia. El corte para la matriz M es declarado por el analista.
- Sin precisión certificada sobre datos reales, cobertura garantizada, carga concurrente a gran escala, ejecución remota o integración de fases 7.5 y 7.6.
