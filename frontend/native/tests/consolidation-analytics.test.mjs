import assert from 'node:assert/strict'
import test from 'node:test'

import { renderAnalyticalWorkspace } from '../js/modules/consolidation-analytics.js'

class TestElement {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase()
    this.children = []
    this.listeners = new Map()
    this.attributes = {}
    this.className = ''
    this.textContent = ''
    this.value = ''
    this.name = ''
    this.type = ''
    this.checked = false
    this.disabled = false
    this.parentNode = null
    this.style = { setProperty() {} }
  }

  append(...nodes) {
    for (const node of nodes) {
      node.parentNode = this
      this.children.push(node)
    }
  }

  replaceChildren(...nodes) {
    this.children = []
    this.append(...nodes)
  }

  addEventListener(name, callback) {
    const listeners = this.listeners.get(name) ?? []
    listeners.push(callback)
    this.listeners.set(name, listeners)
  }

  dispatch(name) {
    const event = { preventDefault() {}, target: this }
    for (const callback of this.listeners.get(name) ?? []) callback(event)
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value)
  }

  get childElementCount() {
    return this.children.length
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null
  }

  querySelectorAll(selector) {
    if (selector === 'input:checked') return walk(this).filter((item) => item.tagName === 'INPUT' && item.checked)
    if (selector === 'input') return walk(this).filter((item) => item.tagName === 'INPUT')
    return []
  }

  click() {
    if (!this.disabled) this.dispatch('click')
  }
}

globalThis.document = {
  createElement: (tagName) => new TestElement(tagName),
  createElementNS: (_namespace, tagName) => new TestElement(tagName),
}

function walk(root) {
  return [root, ...root.children.flatMap(walk)]
}

function findByClass(root, className) {
  return walk(root).find((item) => item.className.split(/\s+/).includes(className))
}

function findText(root, text) {
  return walk(root).find((item) => item.textContent === text)
}

const sources = [
  { source_id: 'sales', logical_name: 'Ventas', rows: 4, columns: ['SKU', 'Amount'] },
  { source_id: 'products', logical_name: 'Productos', rows: 2, columns: ['SKU', 'Family'] },
]
const catalog = {
  tables: [
    { source_id: 'sales', name: 'Ventas', classification: 'fact', grain: 'Una línea por producto' },
    { source_id: 'products', name: 'Productos', classification: 'dimension', grain: 'Una fila por producto' },
  ],
  dimensions: [{ dimension_id: 'family', name: 'Familia', source_id: 'products', column: 'Family', data_type: 'string' }],
  measures: [{ measure_id: 'sales-total', name: 'Ventas totales', source_id: 'sales', expression: 'SUM(Amount)', active: true, unit: 'USD' }],
  hierarchies: [], calendar: null, saved_queries: [],
}

test('la pestaña Analítica expone las seis secciones requeridas y la selección se mantiene aislada', () => {
  let nextQuery
  let nextSubtab
  const query = { fact_source_id: 'sales', dimension_ids: [], measure_ids: [], filters: [], sort_by: [], offset: 0, limit: 100 }
  const root = renderAnalyticalWorkspace({
    sources, catalog, subtab: 'explorer', query, result: null, busy: false, diagnostics: null,
    onSubtab: (value) => { nextSubtab = value }, onQueryChange: (value) => { nextQuery = value },
    onRunQuery() {}, onSaveQuery() {}, onSaveCatalog() {}, onRunSaved() {}, onDeleteSaved() {},
  })
  for (const title of ['Explorador', 'Medidas', 'Biblioteca de Indicadores', 'Dimensiones y jerarquías', 'Inteligencia temporal', 'Consultas guardadas', 'Diagnóstico']) {
    assert.ok(findText(root, title), `falta la subsección ${title}`)
  }
  const familyCheckbox = walk(root).find((item) => item.tagName === 'INPUT' && item.value === 'family')
  familyCheckbox.checked = true
  familyCheckbox.dispatch('change')
  assert.deepEqual(nextQuery.dimension_ids, ['family'])
  findText(root, 'Medidas').click()
  assert.equal(nextSubtab, 'measures')
})

test('la biblioteca muestra categorías, fórmula, disponibilidad y asistente con mapeo explícito', () => {
  let selected
  let configured
  const template = {
    id: 'finance.gross_margin_pct', name: 'Margen porcentual', category: 'Finanzas',
    description: 'Margen recalculado desde componentes.', formula: '(Ventas − costo) / ventas',
    grain: 'Misma granularidad', aggregation: 'No aditiva', unit: '%',
    temporal_context: 'Período de consulta', null_policy: 'No imputar', division_by_zero: 'Nulo',
    quality_requirements: ['Validar moneda'], limitations: ['No promediar porcentajes'],
    fields: [{ id: 'sales', label: 'Ventas', required: true }, { id: 'cost', label: 'Costo', required: true }],
    suggested_measure_ids: { sales: ['sales-total'], cost: [] }, availability: 'configurable', configured: false,
  }
  const root = renderAnalyticalWorkspace({
    sources, catalog, subtab: 'indicators', query: { fact_source_id: null, dimension_ids: [], measure_ids: [], filters: [], sort_by: [], offset: 0, limit: 100 },
    result: null, busy: false, diagnostics: null, indicatorLibrary: { categories: ['Ventas', 'Finanzas'], templates: [template], measures: catalog.measures },
    selectedIndicatorId: template.id, indicatorMappings: {}, indicatorPreview: null,
    onSubtab() {}, onQueryChange() {}, onRunQuery() {}, onSaveQuery() {}, onSaveCatalog() {}, onRunSaved() {}, onDeleteSaved() {},
    onSelectIndicator: (value) => { selected = value }, onIndicatorSearch() {}, onIndicatorCategory() {}, onIndicatorMappingChange() {},
    onPreviewIndicator() {}, onConfigureIndicator: (value) => { configured = value },
  })
  assert.ok(findText(root, 'Margen porcentual'))
  assert.ok(findText(root, 'Hay sugerencias compatibles · confirmar mapeos') || findText(root, 'Configurable · sin mapeo sugerido completo'))
  assert.ok(findText(root, 'Previsualizar indicador'))
  assert.ok(findText(root, 'Guardar como medida'))
  assert.equal(selected, undefined)
  assert.equal(configured, undefined)
})

test('el explorador expone acciones de detalle desde filas y muestra el panel paginado', () => {
  const calls = []
  const query = { fact_source_id: 'sales', dimension_ids: ['family'], measure_ids: ['sales-total'], filters: [], sort_by: [], offset: 0, limit: 100, visualization: { type: 'table' } }
  const detail = {
    measure_id: 'sales-total', measure_name: 'Ventas totales', formula: 'SUM(Amount)', dimensions: { family: 'F1' },
    filters: [], time_context: null, diagnostics: ['Backend autorizado'],
    components: [{ source_id: 'sales', source_name: 'Ventas', columns: ['SKU', 'Amount'], available_columns: ['SKU', 'Amount'],
      total_rows: 1, records: [{ SKU: 'A', Amount: 10 }], offset: 0, limit: 50, traceability: 'Hecho independiente' }],
  }
  const root = renderAnalyticalWorkspace({
    sources, catalog, subtab: 'explorer', query,
    result: { columns: ['Familia', 'Ventas totales'], records: [{ Familia: 'Herramientas', 'Ventas totales': 10, dimension_keys: { family: 'F1' } }], total_rows: 1,
      performance: { total_ms: 1, input_rows: 1, filtered_rows: 1, groups: 1 }, totals: { 'Ventas totales': 10 } },
    busy: false, diagnostics: null, drillthrough: detail, drillthroughRequest: { search: '', columns_by_source: {}, sort_by_by_source: {} },
    onSubtab() {}, onQueryChange() {}, onRunQuery() {}, onSaveQuery() {}, onSaveCatalog() {}, onRunSaved() {}, onDeleteSaved() {},
    onDrillThrough: (...args) => calls.push(args), onDrillPage() {}, onCloseDrillthrough() {}, onDrillSearch() {}, onDrillColumns() {}, onDrillSort() {},
  })
  assert.ok(findText(root, 'Volver al explorador'))
  assert.ok(findText(root, 'Ventas · 1 filas · Hecho independiente'))
  const action = walk(root).find((item) => item.textContent === 'Investigar Herramientas')
  assert.ok(action)
  action.click()
  assert.deepEqual(calls, [['sales-total', { family: 'F1' }]])
})

test('la interfaz de ventanas móviles envía unidad calendario, corte y políticas sin imputar ausentes', () => {
  const rollingCatalog = {
    ...catalog,
    dimensions: [...catalog.dimensions, { dimension_id: 'sale-date', name: 'Fecha de venta', source_id: 'sales', column: 'SaleDate', data_type: 'date' }],
  }
  let updatedQuery
  let executed = false
  const query = { fact_source_id: 'sales', dimension_ids: ['family'], measure_ids: ['sales-total'], filters: [], sort_by: [], offset: 0, limit: 100 }
  const root = renderAnalyticalWorkspace({
    sources, catalog: rollingCatalog, subtab: 'temporal', query, result: null, busy: false, diagnostics: null,
    onSubtab() {}, onQueryChange: (value) => { updatedQuery = value }, onRunQuery: () => { executed = true },
    onSaveQuery() {}, onSaveCatalog() {}, onRunSaved() {}, onDeleteSaved() {},
  })
  walk(root).find((item) => item.name === 'rolling_operation').value = 'rolling_average'
  walk(root).find((item) => item.name === 'rolling_unit').value = 'month'
  walk(root).find((item) => item.name === 'rolling_size').value = '6'
  walk(root).find((item) => item.name === 'rolling_cutoff').value = '2025-12-15'
  findText(root, 'Ejecutar ventana móvil').click()
  assert.equal(executed, true)
  assert.deepEqual(updatedQuery.dimension_ids, ['family', 'sale-date'])
  assert.equal(updatedQuery.time_context, null)
  assert.deepEqual(updatedQuery.rolling_window, {
    dimension_id: 'sale-date', operation: 'rolling_average', unit: 'month', window_size: 6,
    as_of: '2025-12-15', include_current_period: true, allow_partial_history: true,
    missing_period_policy: 'ignore', null_policy: 'ignore',
  })
})

test('el botón de consulta no pasa el evento DOM como contexto temporal', () => {
  let received
  const query = { fact_source_id: 'sales', dimension_ids: [], measure_ids: ['sales-total'], filters: [], sort_by: [], offset: 0, limit: 100 }
  const root = renderAnalyticalWorkspace({
    sources, catalog, subtab: 'explorer', query, result: null, busy: false, diagnostics: null,
    onSubtab() {}, onQueryChange() {}, onRunQuery: (value) => { received = value },
    onSaveQuery() {}, onSaveCatalog() {}, onRunSaved() {}, onDeleteSaved() {},
  })
  findText(root, 'Validar y ejecutar').click()
  assert.equal(received, undefined)
  assert.ok(findByClass(root, 'analytics-query-result'))
})

test('el explorador inicia con selección global segura de hechos, sin privilegiar una fuente', () => {
  const query = { fact_source_id: '', dimension_ids: [], measure_ids: [], filters: [], sort_by: [], offset: 0, limit: 100 }
  const root = renderAnalyticalWorkspace({
    sources, catalog, subtab: 'explorer', query, result: null, busy: false, diagnostics: null,
    onSubtab() {}, onQueryChange() {}, onRunQuery() {}, onSaveQuery() {}, onSaveCatalog() {},
    onRunSaved() {}, onDeleteSaved() {},
  })
  const controls = new Map(walk(root).filter((item) => item.name).map((item) => [item.name, item]))
  assert.equal(controls.get('analytics-fact').value, '__all_facts__')
  assert.ok(findText(root, 'Medidas'))
})

test('la configuración temporal envía comparación y tratamiento de corte al backend', () => {
  let updatedQuery
  let executedContext
  const temporalCatalog = {
    ...catalog,
    dimensions: [...catalog.dimensions, { dimension_id: 'sale-date', name: 'Fecha de venta', source_id: 'sales', column: 'SaleDate', data_type: 'date' }],
    calendar: { source_id: 'sales', column: 'SaleDate', fiscal_start_month: 1 },
  }
  const query = { fact_source_id: 'sales', dimension_ids: [], measure_ids: ['sales-total'], filters: [], sort_by: [], offset: 0, limit: 100 }
  const root = renderAnalyticalWorkspace({
    sources, catalog: temporalCatalog, subtab: 'temporal', query, result: null, busy: false, diagnostics: null,
    onSubtab() {}, onQueryChange: (value) => { updatedQuery = value }, onRunQuery: (value) => { executedContext = value },
    onSaveQuery() {}, onSaveCatalog() {}, onRunSaved() {}, onDeleteSaved() {},
  })
  const controls = new Map(walk(root).filter((item) => item.name).map((item) => [item.name, item]))
  controls.get('time_operation').value = 'mtd'
  controls.get('time_as_of').value = '2024-12-15'
  controls.get('time_comparison').value = 'same_period_last_year'
  controls.get('time_comparison_mode').value = 'equivalent_to_date'
  findText(root, 'Ejecutar ventana temporal').click()
  assert.deepEqual(executedContext, {
    dimension_id: 'sale-date', operation: 'mtd', as_of: '2024-12-15', count: 1,
    comparison: 'same_period_last_year', comparison_mode: 'equivalent_to_date',
  })
  assert.deepEqual(updatedQuery.time_context, executedContext)
})

test('la UI limita MoM y QoQ a ventanas compatibles y no conserva períodos completos en ventanas móviles', () => {
  const temporalCatalog = {
    ...catalog,
    dimensions: [...catalog.dimensions, { dimension_id: 'sale-date', name: 'Fecha de venta', source_id: 'sales', column: 'SaleDate', data_type: 'date' }],
  }
  const root = renderAnalyticalWorkspace({
    sources, catalog: temporalCatalog, subtab: 'temporal', query: { measure_ids: ['sales-total'] }, result: null, busy: false, diagnostics: null,
    onSubtab() {}, onQueryChange() {}, onRunQuery() {}, onSaveQuery() {}, onSaveCatalog() {}, onRunSaved() {}, onDeleteSaved() {},
  })
  const controls = new Map(walk(root).filter((item) => item.name).map((item) => [item.name, item]))
  const operation = controls.get('time_operation')
  const comparison = controls.get('time_comparison')
  const mode = controls.get('time_comparison_mode')
  assert.equal(comparison.children.some((item) => item.value === 'previous_month'), false)
  operation.value = 'mtd'
  operation.dispatch('change')
  assert.equal(comparison.children.some((item) => item.value === 'previous_month'), true)
  assert.equal(comparison.children.some((item) => item.value === 'previous_quarter'), false)
  comparison.value = 'previous_month'
  operation.value = 'last_n_days'
  mode.value = 'full_period'
  operation.dispatch('change')
  assert.equal(comparison.value, '')
  assert.equal(mode.value, 'equivalent_to_date')
})

test('el resultado muestra variación sobre períodos del backend, no sobre las filas visibles', () => {
  const root = renderAnalyticalWorkspace({
    sources, catalog, subtab: 'explorer',
    query: { fact_source_id: 'sales', dimension_ids: [], measure_ids: ['sales-total'], filters: [], sort_by: [], offset: 0, limit: 100 },
    result: {
      columns: ['Ventas totales'], records: [{ 'Ventas totales': 150 }], totals: { 'Ventas totales': 150 },
      total_rows: 1, revision: 1, cache: 'miss', performance: { total_ms: 1 },
      comparison: {
        period: 'same_period_last_year', mode: 'equivalent_to_date', window: { start: '2023-12-01', end: '2023-12-15' },
        current_window: { start: '2024-12-01', end: '2024-12-15' }, totals: { 'Ventas totales': 100 },
        absolute_change: { 'Ventas totales': 50 }, percent_change: { 'Ventas totales': 50 },
      },
    },
    busy: false, diagnostics: null, onSubtab() {}, onQueryChange() {}, onRunQuery() {}, onSaveQuery() {},
    onSaveCatalog() {}, onRunSaved() {}, onDeleteSaved() {},
  })
  assert.ok(walk(root).some((item) => item.textContent.includes('corte equivalente')))
  assert.ok(walk(root).some((item) => item.textContent === '50%'))
})

test('la pestaña Diagnóstico muestra el plan y el resultado limitado', () => {
  const root = renderAnalyticalWorkspace({
    sources, catalog, subtab: 'diagnostics', query: { fact_source_id: 'sales', dimension_ids: [], measure_ids: ['sales-total'], filters: [] },
    result: { columns: ['Ventas totales'], records: [{ 'Ventas totales': 9 }], total_rows: 1, revision: 3, cache: 'miss',
      performance: { total_ms: 2, input_rows: 4, filtered_rows: 4, groups: 1 }, plan: { engine: 'pandas' } },
    busy: false, diagnostics: { valid: true, plan: { table_ids: ['sales'] } },
    onSubtab() {}, onQueryChange() {}, onRunQuery() {}, onSaveQuery() {}, onSaveCatalog() {}, onRunSaved() {}, onDeleteSaved() {},
  })
  assert.ok(findText(root, 'Plan de consulta') || findByClass(root, 'analytics-plan'))
  assert.ok(walk(root).some((item) => item.textContent.includes('4 filas de entrada')))
})

test('la matriz consume agregaciones y totales calculados por el backend', () => {
  const root = renderAnalyticalWorkspace({
    sources,
    catalog,
    subtab: 'explorer',
    query: { fact_source_id: 'sales', dimension_ids: ['family'], measure_ids: ['sales-total'], filters: [], sort_by: [], offset: 0, limit: 100,
      matrix: { column_dimension_id: 'family', measure_id: 'sales-total' } },
    result: { columns: ['Familia', 'Ventas totales'], records: [
      { Familia: 'A', 'Ventas totales': 20, dimension_keys: { family: 'A' } }, { Familia: 'B', 'Ventas totales': 30, dimension_keys: { family: 'B' } },
    ], totals: { 'Ventas totales': 50 }, total_rows: 2, revision: 1, cache: 'miss', performance: { total_ms: 1 },
      matrix: { measure_id: 'sales-total', column_dimension_id: 'family', row_dimension_ids: [], columns: [{ token: '["A"]', key: 'A', label: 'A' }, { token: '["B"]', key: 'B', label: 'B' }],
        rows: [{ keys: {}, labels: {}, cells: { '["A"]': 20, '["B"]': 30 }, total: 50 }], column_totals: { '["A"]': 20, '["B"]': 30 }, grand_total: 50, truncated_columns: 0 } },
    busy: false, diagnostics: null, onSubtab() {}, onQueryChange() {}, onRunQuery() {}, onSaveQuery() {},
    onSaveCatalog() {}, onRunSaved() {}, onDeleteSaved() {},
  })
  assert.ok(findByClass(root, 'analytics-matrix-view'))
  assert.ok(walk(root).some((item) => item.textContent.includes('Total del contexto actual')))
  assert.ok(walk(root).some((item) => item.textContent.includes('totales recalculados en el backend')))
})

test('el gráfico SVG y el filtro interactivo conservan las claves semánticas estables', () => {
  let nextQuery
  let ran = false
  const root = renderAnalyticalWorkspace({
    sources, catalog, subtab: 'explorer',
    query: { fact_source_id: null, dimension_ids: ['family'], measure_ids: ['sales-total'], filters: [], sort_by: [], offset: 0, limit: 100,
      visualization: { type: 'bar_horizontal', dimension_id: 'family', measure_id: 'sales-total', trend_direction: 'neutral' } },
    result: { columns: ['Familia', 'Ventas totales'], records: [{ Familia: 'Muebles', 'Ventas totales': 30, dimension_keys: { family: 'F-01' } }],
      totals: { 'Ventas totales': 30 }, total_rows: 1, revision: 1, cache: 'miss', performance: { total_ms: 1 }, plan: { engine: 'pandas' } },
    busy: false, diagnostics: null, onSubtab() {}, onQueryChange: (value) => { nextQuery = value }, onRunQuery: () => { ran = true },
    onSaveQuery() {}, onSaveCatalog() {}, onRunSaved() {}, onDeleteSaved() {},
  })
  assert.ok(findByClass(root, 'analytics-chart'))
  assert.ok(walk(root).some((item) => item.tagName === 'SVG'))
  findText(root, 'Aplicar selección como filtro').click()
  assert.deepEqual(nextQuery.filters, [{ dimension_id: 'family', operator: 'eq', value: 'F-01' }])
  assert.equal(ran, true)
})

test('el editor guarda configuración semiaditiva compuesta y bloquea promedio con arrastre', () => {
  const saved = []
  const measureCatalog = {
    ...catalog,
    dimensions: [
      ...catalog.dimensions,
      { dimension_id: 'sku-key', name: 'Código de producto', source_id: 'products', column: 'SKU', key_column: 'SKU', data_type: 'string' },
      { dimension_id: 'warehouse-key', name: 'Almacén', source_id: 'sales', column: 'Warehouse', key_column: 'Warehouse', data_type: 'string' },
      { dimension_id: 'sale-date', name: 'Fecha snapshot', source_id: 'sales', column: 'SaleDate', data_type: 'date' },
    ],
  }
  const measureSources = [
    { ...sources[0], columns: ['SKU', 'Amount', 'Warehouse', 'SaleDate'] },
    sources[1],
  ]
  const root = renderAnalyticalWorkspace({
    sources: measureSources, catalog: measureCatalog, subtab: 'measures', query: {}, result: null, busy: false, diagnostics: null,
    onSubtab() {}, onQueryChange() {}, onRunQuery() {}, onSaveQuery() {},
    onSaveCatalog: (value) => saved.push(value), onRunSaved() {}, onDeleteSaved() {},
  })
  const controls = new Map(walk(root).filter((item) => item.name).map((item) => [item.name, item]))
  controls.get('measure_name').value = 'Inventario al cierre'
  controls.get('measure_expression').value = 'SUM(Amount)'
  controls.get('measure_aggregation').value = 'semi_additive'
  controls.get('measure_snapshot_date').value = 'sale-date'
  controls.get('measure_snapshot_date').dispatch('change')
  controls.get('measure_snapshot_policy').value = 'closing_balance'
  controls.get('measure_snapshot_scope').value = 'until_cutoff'
  const product = walk(root).find((item) => item.tagName === 'INPUT' && item.value === 'sku-key')
  const warehouse = walk(root).find((item) => item.tagName === 'INPUT' && item.value === 'warehouse-key')
  const entityFamily = walk(findByClass(root, 'analytics-semi-entity')).find((item) => item.tagName === 'INPUT' && item.value === 'family')
  const family = walk(findByClass(root, 'analytics-semi-additive')).find((item) => item.tagName === 'INPUT' && item.value === 'family')
  product.checked = true
  warehouse.checked = true
  entityFamily.checked = false
  family.checked = true
  findByClass(root, 'analytics-definition-form').dispatch('submit')
  assert.deepEqual(saved[0].measures.at(-1).semi_additive, {
    temporal_dimension_id: 'sale-date', entity_dimension_ids: ['sku-key', 'warehouse-key'],
    policy: 'closing_balance', snapshot_scope: 'until_cutoff', additive_dimension_ids: ['family'],
    missing_date_policy: 'exclude', missing_entity_policy: 'error', carry_forward: false,
  })

  controls.get('measure_snapshot_policy').value = 'snapshot_average'
  walk(root).find((item) => item.tagName === 'INPUT' && item.value === 'carry-forward').checked = true
  globalThis.alert = () => {}
  findByClass(root, 'analytics-definition-form').dispatch('submit')
  delete globalThis.alert
  assert.equal(saved.length, 1)
})

test('la paginación del explorador cambia offset y tamaño sin alterar los totales del backend', () => {
  let nextQuery
  let runCount = 0
  const root = renderAnalyticalWorkspace({
    sources, catalog, subtab: 'explorer',
    query: { fact_source_id: 'sales', dimension_ids: ['family'], measure_ids: ['sales-total'], filters: [], sort_by: [], offset: 0, limit: 100 },
    result: { columns: ['Familia', 'Ventas totales'], records: [{ Familia: 'A', 'Ventas totales': 10, dimension_keys: { family: 'A' } }],
      totals: { 'Ventas totales': 99 }, total_rows: 250, offset: 0, limit: 100, revision: 1, cache: 'miss', performance: { total_ms: 1 }, plan: { engine: 'pandas' } },
    busy: false, diagnostics: null, onSubtab() {}, onQueryChange: (value) => { nextQuery = value }, onRunQuery: () => { runCount += 1 },
    onSaveQuery() {}, onSaveCatalog() {}, onRunSaved() {}, onDeleteSaved() {},
  })
  findText(root, 'Siguiente').click()
  assert.equal(nextQuery.offset, 100)
  const pageSize = walk(root).find((item) => item.name === 'analytics-page-size')
  pageSize.value = '50'
  pageSize.dispatch('change')
  assert.equal(nextQuery.limit, 50)
  assert.equal(nextQuery.offset, 0)
  assert.equal(runCount, 2)
  assert.ok(walk(root).some((item) => item.textContent.includes('99')))
})

test('cambiar de dimensión quita filtros, contexto temporal y matriz obsoletos', () => {
  let nextQuery
  const root = renderAnalyticalWorkspace({
    sources,
    catalog,
    subtab: 'explorer',
    query: {
      fact_source_id: 'sales', dimension_ids: ['family'], measure_ids: ['sales-total'],
      filters: [{ dimension_id: 'family', operator: 'eq', value: 'A' }], sort_by: [], offset: 0, limit: 100,
      matrix: { column_dimension_id: 'family', measure_id: 'sales-total' },
      time_context: { dimension_id: 'family', operation: 'mtd', as_of: '2026-01-01', count: 1 },
    },
    result: null, busy: false, diagnostics: null, onSubtab() {},
    onQueryChange: (value) => { nextQuery = value }, onRunQuery() {}, onSaveQuery() {},
    onSaveCatalog() {}, onRunSaved() {}, onDeleteSaved() {},
  })
  const familyCheckbox = walk(root).find((item) => item.tagName === 'INPUT' && item.value === 'family')
  familyCheckbox.checked = false
  familyCheckbox.dispatch('change')
  assert.deepEqual(nextQuery.dimension_ids, [])
  assert.deepEqual(nextQuery.filters, [])
  assert.equal(nextQuery.time_context, null)
  assert.equal(nextQuery.matrix, null)
})