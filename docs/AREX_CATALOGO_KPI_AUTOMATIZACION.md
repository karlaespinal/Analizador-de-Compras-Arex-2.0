# Anexo B · Contratos empresariales propuestos para seleccionar indicadores

[Volver al informe](AREX_AUDITORIA_AUTOMATIZACION_IA.md)

**Estado.** Propuesta para aprobación de negocio. El registro inspeccionado contiene 57 plantillas en `backend/services/consolidation/analytics/indicators.py:52–116`. Las fichas siguientes cubren el objetivo solicitado, sin equivalencia uno a uno con ese registro. Los identificadores de plantilla indican una base de reutilización y no garantizan la existencia de campos o una medida lista. **Composición** requiere combinar medidas, consultas o reglas existentes. **Ampliación** requiere lógica o clasificación adicional antes de ofrecer el indicador. No se añadieron definiciones al producto.

**Reglas comunes.** Cada definición hereda los campos del indicador del que depende, la empresa, la fuente y su revisión. Fijar calendario y período T, zona horaria, estado de documentos admitido, signo, grano y responsable de aprobación. M es moneda homogénea, U unidad normalizada, V ventas netas, C costo de ventas, B beneficio bruto, D demanda media diaria, H horizonte. SKU significa artículo. Los nombres son conceptos por resolver contra columnas existentes. No implican campos físicos inventados. Cada versión aprobada debe guardar fórmula, mapeo exacto, reglas de nulos, denominador, tolerancia y prueba de referencia.

- Mantener importes por moneda o convertir con tasa, vigencia, fuente y método aprobados. Redondear conforme al contrato. No mezclar unidades incompatibles.
- Los porcentajes representan 100 × razón. Si el motor devuelve una fracción, formatear una sola vez. Con denominador nulo o cero devolver no disponible con motivo. Revisar bases negativas y devoluciones por separado.
- Recalcular ratios y distintos con el conjunto total del nivel solicitado. Sumar importes de flujo una sola vez por hecho. Los saldos se agregan entre entidades disjuntas a igual corte, nunca a través del tiempo. Un faltante no representa cero.
- La agregación y el grano se indican por fila. Una clasificación o una estimación exige versión de regla, población e intervalo. Si el dato requerido no existe o su uso no está autorizado, bloquear solo los indicadores dependientes y explicar el motivo.

## Ventas

| Indicador y definición | Fórmula y campos requeridos | Unidad, grano y agregación | Validación y base |
|---|---|---|---|
| Ventas brutas antes de ajustes | Σ importe bruto de línea o Σ cantidad × precio bruto | M por línea y T, suma | Excluir impuestos según contrato, no repetir cabeceras. sales.gross |
| Ventas totales netas V | Σ bruto − Σ descuentos − Σ devoluciones | M por línea y T, suma | No volver a descontar un importe neto. sales.net |
| Unidades vendidas netas | Σ cantidad vendida − Σ devuelta con factor de unidad | U por artículo y T, suma | Confirmar signo y equivalencia de presentación. sales.units |
| Crecimiento de ventas | (V actual − V base) / V base con fecha y período comparable | % por T, recalcular | Base positiva y mismos días efectivos. sales.growth |
| Ticket promedio | V / número distinto de factura válida por serie y sucursal | M por documento y T, razón | Evitar contar líneas, fijar tratamiento de notas de crédito. sales.ticket |
| Participación de familia, marca o producto | V del miembro / V de referencia general, filtrada o padre | % por dimensión y T, recalcular | Mostrar denominador y productos sin asignar. sales.share y share_scope |
| Variación mensual | V mes − V mes anterior y diferencia / V mes anterior | M y % por mes, comparar agregados | Mes parcial frente a días equivalentes. Composición temporal |
| Variación anual | V de T − V de T del año previo y diferencia / V previa | M y % por período, recalcular | Definir calendario fiscal, bisiesto y cierre. Composición temporal |
| Tendencia de ventas | Media móvil de V en n períodos acordados | M por período, media de totales | n observaciones completas. No rellenar huecos sin evidencia. Composición |
| Estacionalidad | Media del cociente V del mes / media mensual de su año en ciclos completos | Índice por mes, media entre años | Exigir al menos dos ciclos completos como regla inicial y revisar rupturas. Ampliación |

## Finanzas

| Indicador y definición | Fórmula y campos requeridos | Unidad, grano y agregación | Validación y base |
|---|---|---|---|
| Ingresos reconocidos | Σ asiento de ingreso con signo, fecha y cuenta autorizada | M por asiento y T, suma | Conciliar con mayor. Facturación no equivale necesariamente a reconocimiento. Composición |
| Costo de ventas C | Σ costo extendido o Σ unidades × costo unitario vigente | M por línea y T, suma | Método y devoluciones compatibles. Costos faltantes bloquean el margen. Composición |
| Beneficio bruto B | V − C de las mismas operaciones | M por T, diferencia agregada | Igual moneda y alcance de ventas. finance.gross_margin |
| Margen bruto | B / V | % por T, cociente de sumas | No promediar márgenes de fila. finance.gross_margin_pct |
| Margen operativo | Resultado operativo validado / ingresos reconocidos | % por entidad y T, recalcular | Requiere gastos operativos completos y conciliados. finance.operating_margin |
| Rentabilidad por producto, cliente o vendedor | B de la entidad y B / V por clave dimensional | M y % por entidad y T, diferencia y razón | Denominar margen bruto. Para neto exigir gastos asignados. Composición |
| Variación presupuestaria | Real − presupuesto y diferencia / presupuesto | M y % por centro, cuenta y T, agregar cada hecho antes de comparar | Versión de presupuesto fijada y sentido favorable según cuenta. finance.budget_variance y finance.budget_variance_pct |

## Inventario

| Indicador y definición | Fórmula y campos requeridos | Unidad, grano y agregación | Validación y base |
|---|---|---|---|
| Valor del inventario | Σ saldo de cierre × costo aplicable por artículo | M por SKU, almacén y corte, último saldo por entidad | Método de valorización y corte comunes. inventory.valued |
| Inventario promedio | Σ valor diario × días representados / días cubiertos | M por SKU y T, media ponderada | Comprobar continuidad y método. inventory.average requiere medida previa |
| Rotación | C / inventario promedio al costo | Veces en T, razón agregada | Mismo período y valoración. No anualizar sin indicarlo. inventory.turnover |
| Cobertura | Stock disponible utilizable / D | Días por SKU y almacén al corte, recalcular | D positiva, excluir reservas y bloqueos una vez. inventory.coverage |
| Días de inventario | Inventario promedio × días de T / C | Días por T, razón | Distinguir saldo promedio financiero de cobertura actual. inventory.days |
| Sin movimiento | Saldo positivo y ninguna salida válida dentro de T | Conteo distinto de SKU y M de sus saldos al corte | Historial completo y fecha de alta. inventory.no_movement requiere clasificación previa |
| Baja rotación | Rotación positiva menor al umbral por familia en T | Etiqueta por SKU y T, contar distintos | Umbral empresarial, separar nuevos y estacionales. Ampliación |
| Sobreinventario | Máximo de 0 y disponible − objetivo máximo, multiplicar por costo para valor | U y M por SKU y corte, sumar excedentes | Validar objetivo y reservas. inventory.excess usa medida ya definida |
| Riesgo de agotamiento | Primer día con disponible inicial + entradas confirmadas acumuladas − demanda acumulada menor que 0 | Fecha y alerta por SKU y almacén, mínimo día | Fechas fiables, sin duplicar tránsito. inventory.stockout histórico no sustituye esta proyección. Composición |
| ABC por contribución | Ordenar consumo valorizado descendente, acumular cuota y aplicar cortes aprobados | Clase por SKU y T, contar distintos por clase | Población completa, regla de empates y devoluciones. Ampliación |
| XYZ por variabilidad | Desviación de demanda periódica / media y umbrales por clase | Coeficiente y clase por SKU y T, recalcular | Media positiva, frecuencia uniforme y suficientes observaciones. Ampliación |

## Compras y planificación

| Indicador y definición | Fórmula y campos requeridos | Unidad, grano y agregación | Validación y base |
|---|---|---|---|
| Demanda histórica | Σ demanda válida y D = Σ demanda / días observados | U y U/día por SKU y T, suma y razón | Ventas observadas pueden subestimar demanda en quiebres. planning.demand |
| Plazo de entrega | Media de fecha de recepción − fecha de emisión por orden y línea | Días por proveedor y SKU, media de entregas definidas | Acordar entrega parcial o final y calendario. purchases.lead_time |
| Stock de seguridad | Parámetro aprobado por SKU o cuantil de demanda durante plazo menos demanda media de ese plazo, mínimo 0 | U por almacén y corte, saldo | Nivel de servicio, historia y método aprobados. planning.safety_stock acepta medida configurada |
| Punto de reorden | D × plazo en días + stock de seguridad | U por SKU y corte, recalcular | Compatibilidad de plazos y demanda. planning.reorder |
| Compras pendientes | Σ cantidad pedida − recibida − cancelada por línea abierta | U por orden y corte, sumar saldos abiertos | Verificar recepciones parciales y sobreentregas. Composición con Proyectado |
| Mercancía en tránsito | Σ despachada − recibida − pérdida confirmada por envío abierto | U por envío y corte, saldo | Vincular a orden. Es subconjunto posible de pendientes. Composición |
| Necesidad de reposición | Máximo de 0 y demanda hasta H + seguridad − disponible − entradas únicas dentro de H | U por SKU, almacén y horizonte, sumar tras evaluar cada SKU | Ajustar lotes, mínimos y horizonte. Evitar sumar tránsito dos veces. Composición con Proyectado |
| Proyección de compras | Simular saldos sucesivos y órdenes sugeridas por fecha de necesidad menos plazo, valorar por precio de compra | U y M por SKU y fecha, sumar órdenes únicas | Aplicar restricciones, trazabilidad y escenarios. Propuesta sin compromiso de compra. Composición |
| Demanda pronosticada | Predicción del motor seleccionado con serie, frecuencia y horizonte aprobados | U por SKU y período futuro, agregar predicciones compatibles | Validación temporal, referencia simple, error WAPE y sesgo. Sin historia suficiente, bloquear. Motor predictivo y planning.wape |

## Clientes

| Indicador y definición | Fórmula y campos requeridos | Unidad, grano y agregación | Validación y base |
|---|---|---|---|
| Activos | Clientes distintos con compra válida en T | Clientes por T, recuento distinto | Excluir anónimos e identidad no resuelta. sales.customers |
| Nuevos | Clientes cuya primera compra histórica cae en T | Clientes por cohorte, distintos | Exigir historia anterior o etiquetar primera compra observada. Composición |
| Frecuencia de compra | Facturas distintas válidas / clientes activos | Compras por cliente en T, razón | Clave de documento completa. sales.frequency |
| Recencia | Corte − fecha de última compra válida hasta el corte | Días por cliente, última fecha | No incluir compras futuras. Sin historial devolver desconocido. Composición |
| Valor promedio por cliente | V atribuible / clientes activos | M por cliente en T, razón | Excluir ventas sin cliente del numerador. Composición |
| Concentración | V de los k mejores clientes / V atribuible del universo | % por T y k, recalcular ranking | Declarar k, empates y cobertura. Calcular antes de paginar. Composición |
| Segmentación RFM | Clasificar recencia, número de transacciones y V por intervalos o cuantiles aprobados | Segmento por cliente y T, contar distintos | Población comparable, política de empates y grupos pequeños. Ampliación |

## Vendedores

| Indicador y definición | Fórmula y campos requeridos | Unidad, grano y agregación | Validación y base |
|---|---|---|---|
| Ventas por vendedor | V atribuida por vendedor o ponderada por reparto aprobado | M por vendedor y T, suma | Pesos por línea suman uno. seller.sales |
| Cumplimiento de objetivos | V atribuida / cuota asignada del período | % por vendedor y T, cociente de sumas | Meta única en el grano correcto. seller.attainment |
| Rentabilidad | V atribuida − costo atribuible y diferencia / V atribuida | M y % por vendedor y T, recalcular | Reparto de costo consistente. seller.margin más razón |
| Cartera atendida | Clientes distintos con compra al vendedor | Clientes por vendedor y T, distintos | No sumar carteras solapadas. Cartera asignada requiere padrón vigente. seller.customers |
| Productividad | V atribuida / horas comerciales registradas | M por hora, vendedor y T, razón | Horas positivas y calendario alineado. seller.productivity |
| Participación por zona | V del vendedor en zona / V total de la zona | % por zona, vendedor y T, razón del grupo | Jerarquía zona → vendedor y vigencia territorial. seller.share más share_scope |
| Evolución del desempeño | (V actual − V comparable) / V comparable | % por vendedor y períodos, recalcular | Controlar antigüedad, cambios de territorio y base. seller.growth |

## Implementación automática inicial (borrador local)

El endpoint `POST /api/v1/consolidation/projects/{id}/analytics/auto-report` reutiliza el catálogo vigente, perfiles locales y el motor de consultas. Las medidas generadas son efímeras, llevan estado no certificado y no se guardan en las 57 plantillas ni en el catálogo persistente.

En este incremento se admiten solamente columnas numéricas con concepto explícito y agregación compatible: ventas netas o brutas, costo de ventas, descuentos, devoluciones, importe/cantidad de compras, unidades vendidas y valor explícito de inventario. El importe de compras requiere moneda ISO única verificada. El valor de inventario, al ser un saldo semiaditivo, solo se suma si existe una columna reconocida como fecha de corte, completa y con un único corte en toda la fuente. La vista no permite elegir una fecha de corte: varias fechas, fechas ausentes o columnas de corte ambiguas bloquean ese KPI hasta filtrar la fuente a un solo corte o configurar una política semiaditiva. Se reconocen, entre otros, encabezados como `Costo_Venta_RD`, `Valor_Orden_RD` y `Valor_Stock_Fisico_RD`; el sufijo `RD` no se interpreta como moneda. Beneficio bruto y margen porcentual son preliminares y solo se proponen si ventas netas y costo de ventas están completos, en la misma fuente, con costo no negativo y moneda ISO única verificada. Si faltan esas condiciones, se muestran los motivos de exclusión; no se imputan ceros ni se infiere la moneda.

El informe también evalúa las 57 plantillas del catálogo y compila como medidas efímeras adicionales únicamente las que tengan un mapeo único de medidas activas de la misma fuente de hechos y superen `compile_indicator` y la validación del catálogo. Se limitan a 10 compilaciones por fuente; no se combinan hechos desconectados, no se reactivan medidas archivadas y los indicadores que dependan de snapshots con varios cortes, períodos, dimensiones o definiciones no confirmadas continúan pendientes. El Dashboard informa cuántos KPI se calcularon, cuántas plantillas hay en la biblioteca, cuántas compatibles se compilaron y cuántas requieren datos o definiciones adicionales. La cifra de la biblioteca no significa que los 57 indicadores sean aplicables a cada proyecto.

Los gráficos se agrupan por dimensiones temporales de cardinalidad baja de la misma fuente o de otra fuente conectada mediante una relación ya confirmada. Antes de usar una relación, el informe vuelve a verificar cardinalidad, claves, nulos, cobertura y riesgo de multiplicación sobre la revisión actual; excluye las rutas ambiguas, incompletas o N:N. La agrupación y el total general se ejecutan en el motor analítico existente. En el Dashboard normal, las tarjetas KPI se organizan por separado de las visualizaciones; las barras horizontales ajustan su escala y alto al número de categorías y usan una cuadrícula adaptable. El borrador no confirma relaciones, transforma libros, publica ni guarda un Dashboard; el límite es 250.000 filas por fuente, 1.000.000 total por ejecución, 12 fuentes, dos dimensiones por fuente y 20 categorías por dimensión.

El endpoint `POST /api/v1/consolidation/projects/{id}/model/auto-build` crea un mapa visual reversible con todas las fuentes del proyecto y las relaciones confirmadas que el Modelador reconoce. No confirma propuestas de Relaciones Inteligentes ni marca automáticamente tablas como hechos o dimensiones. El mapa se amplía al agregar fuentes mientras permanezca en estado automático; una edición guardada manualmente prevalece y no se sobrescribe.

## Evaluación de disponibilidad en Dashboard

El endpoint autenticado `GET /api/v1/consolidation/projects/{id}/analytics/indicators` evalúa las 57 plantillas sobre la revisión actual del proyecto. Devuelve cada plantilla como `available`, `requires_configuration`, `ambiguous` o `not_available`, con motivos seguros, fuentes/medidas candidatas, dimensiones elegibles y relaciones confirmadas revalidadas. La evaluación vuelve a perfilar las fuentes autorizadas con límites acotados, incorpora solo medidas y dimensiones temporales con evidencia local y exige que `engine.build_query_plan()` acepte la consulta antes de ofrecerla como disponible. El importe de compras solo se ofrece con moneda comprobada; el valor de inventario exige un único corte completo y bloquea sumas entre fechas o medidas semiaditivas sin contexto temporal. Si cambia la revisión durante la evaluación, devuelve conflicto y no presenta una lista obsoleta.

El origen **Dashboard → Origen del análisis → Consolidación de Datos** presenta **Ventas**, **Vendedores**, **Inventario** y **Compras**, con filtro de estado y explicación de faltantes. **Ejecutar KPI** envía únicamente el ID efímero y la revisión esperada a `POST /api/v1/consolidation/projects/{id}/analytics/indicators/execute`; el backend vuelve a calcular elegibilidad, valida dimensión y revisión, y ejecuta `engine.build_query_plan()`/`engine.run_query()`. Una dimensión de vendedor o proveedor requiere una ruta confirmada que pase la validación del motor. Para medidas aditivas agrupadas, el backend compara grupos con el total general y bloquea una discrepancia.

Los candidatos, medidas y dimensiones de ejecución siguen siendo efímeros y no actualizan el catálogo. En el origen de Consolidación del Dashboard se pueden guardar hasta 25 configuraciones privadas de borrador por proyecto, con hasta 12 KPIs por borrador; se guarda la plantilla/candidato, dimensión, visualización y revisión, no las cifras históricas. Al abrir un borrador, cada KPI se vuelve a validar y calcular contra la revisión vigente. Si la revisión cambió, el borrador se marca obsoleto y no se ejecuta hasta actualizarlo. La persistencia requiere un proyecto guardado y la migración `20261228000100_consolidation_indicator_drafts.sql` aplicada en el entorno local correspondiente.

Estos borradores no certifican KPIs, no guardan medidas en el catálogo, ni publican o guardan un Dashboard compartido. El Dashboard identifica revisión, fórmula, unidad/moneda, relaciones utilizadas, conciliación y advertencia de resultado no certificado. Finanzas y Planificación siguen fuera de la vista KPI inicial; los filtros globales y la automatización generativa también quedan fuera de este incremento.
