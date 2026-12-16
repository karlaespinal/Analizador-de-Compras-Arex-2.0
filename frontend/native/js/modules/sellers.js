import { bindAgent, unbindAgent } from '../services/agent.js'
import { getActiveCompanyId } from '../services/active-company.js'
import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { requestApi, uploadFile } from '../services/api-client.js'

const blockLabels = { comercial: 'Comercial', proveedores: 'Proveedores' }
const monthFields = [
  ['historicalUnitsM12', 'Unidades · M.12'],
  ['historicalUnitsM1', 'Unidades · M.1'],
  ['historicalSalesM12', 'Ventas netas · M.12'],
  ['historicalSalesM1', 'Ventas netas · M.1'],
]

function emptyBlock() {
  return {
    sourceType: 'dataset', file: null, preview: null, sheet: '', headerRow: 1,
    fields: [], mapping: {}, mappingSourceKey: '', connectionId: '', schema: '', table: '',
    catalog: null, sqlColumns: [], sourceError: '',
    historicalUnitsM12: '', historicalUnitsM1: '', historicalSalesM12: '', historicalSalesM1: '',
    analysis: null, loading: false,
  }
}

function emptyState() {
  return {
    accessToken: '', initialized: false, activeBlock: 'comercial',
    blocks: { comercial: emptyBlock(), proveedores: emptyBlock() },
    connections: [], connectionsError: '', error: '',
  }
}

let state = emptyState()

function block(id = state.activeBlock) {
  return state.blocks[id]
}

function formatNumber(value, digits = 2) {
  if (value === null || value === undefined || !Number.isFinite(value)) return 'No disponible'
  return value.toLocaleString('es-ES', { maximumFractionDigits: digits })
}

function connectionPath(connectionId, suffix = '') {
  return `/api/v1/related-tables/connections/${encodeURIComponent(connectionId)}${suffix}`
}

function schemaQuery(schema) {
  return schema ? `?schema=${encodeURIComponent(schema)}` : ''
}

function deleteDataset(datasetId, token) {
  if (!datasetId || !token) return Promise.resolve()
  return requestApi(`/api/v1/data/${encodeURIComponent(datasetId)}`, { method: 'DELETE', token }).catch(() => undefined)
}

async function suggestMapping(container, blockId, columns, sourceKey) {
  const current = state
  if (!columns.length || !current.accessToken) return
  const result = await requestApi('/api/v1/sellers/mapping', {
    method: 'POST', token: current.accessToken,
    body: { block: blockId, columns },
  })
  if (state !== current) return
  const target = current.blocks[blockId]
  target.fields = result.fields
  target.mapping = result.mapping
  target.mappingSourceKey = sourceKey
  target.analysis = null
  if (current.activeBlock === blockId) render(container)
}

async function loadConnections(container) {
  const current = state
  try {
    current.connections = await requestApi('/api/v1/related-tables/connections', { token: current.accessToken })
    if (state === current) render(container)
  } catch (error) {
    if (state === current) {
      current.connectionsError = error instanceof Error ? error.message : 'No se pudieron leer las conexiones SQL.'
      render(container)
    }
  }
}

async function loadCatalog(container, blockId) {
  const current = state
  const target = current.blocks[blockId]
  if (!target.connectionId || target.sourceType !== 'sql') return
  target.catalog = null
  target.sourceError = ''
  render(container)
  try {
    const catalog = await requestApi(connectionPath(target.connectionId, `/catalog${schemaQuery(target.schema)}`), { token: current.accessToken })
    if (state !== current || current.blocks[blockId] !== target || target.sourceType !== 'sql') return
    target.catalog = catalog
    if (!target.table || !catalog.tables.some((item) => item.name === target.table)) target.table = catalog.tables[0]?.name ?? ''
    if (target.table) await loadColumns(container, blockId)
  } catch (error) {
    if (state === current && current.blocks[blockId] === target) {
      target.sourceError = error instanceof Error ? error.message : 'No se pudo consultar el catálogo SQL.'
      if (current.activeBlock === blockId) render(container)
    }
  } finally {
    if (state === current && current.blocks[blockId] === target && current.activeBlock === blockId) render(container)
  }
}

async function loadColumns(container, blockId) {
  const current = state
  const target = current.blocks[blockId]
  const table = target.table
  if (!target.connectionId || !table) return
  try {
    const result = await requestApi(connectionPath(target.connectionId, `/tables/${encodeURIComponent(table)}/columns${schemaQuery(target.schema)}`), { token: current.accessToken })
    if (state !== current || current.blocks[blockId] !== target || target.table !== table) return
    target.sqlColumns = result.columns
    const sourceKey = `sql:${target.connectionId}:${target.schema}:${table}`
    if (target.mappingSourceKey !== sourceKey) await suggestMapping(container, blockId, result.columns.map((item) => item.Columna), sourceKey)
    else if (current.activeBlock === blockId) render(container)
  } catch (error) {
    if (state === current && current.blocks[blockId] === target) {
      target.sourceError = error instanceof Error ? error.message : 'No se pudieron leer las columnas de la tabla SQL.'
      if (current.activeBlock === blockId) render(container)
    }
  }
}

async function uploadSource(container) {
  const current = state
  const blockId = current.activeBlock
  const target = current.blocks[blockId]
  if (!target.file || !current.accessToken) {
    current.error = 'Selecciona un archivo CSV o Excel para continuar.'
    render(container)
    return
  }
  target.loading = true
  current.error = ''
  render(container)
  try {
    const preview = await uploadFile('/api/v1/data/preview', target.file, { company_id: getActiveCompanyId(),
      sheet: target.sheet || undefined,
      header_row: target.headerRow,
    }, current.accessToken)
    if (state !== current || current.blocks[blockId] !== target) {
      await deleteDataset(preview.dataset_id, current.accessToken)
      return
    }
    const suggestion = await requestApi('/api/v1/sellers/mapping', {
      method: 'POST', token: current.accessToken,
      body: { block: blockId, columns: preview.columns },
    })
    if (state !== current || current.blocks[blockId] !== target) {
      await deleteDataset(preview.dataset_id, current.accessToken)
      return
    }
    const oldDatasetId = target.preview?.dataset_id
    target.preview = preview
    target.sheet = preview.selected_sheet ?? ''
    target.headerRow = preview.header_row
    target.fields = suggestion.fields
    target.mapping = suggestion.mapping
    target.mappingSourceKey = `dataset:${preview.dataset_id}`
    target.analysis = null
    if (oldDatasetId && oldDatasetId !== preview.dataset_id) void deleteDataset(oldDatasetId, current.accessToken)
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo preparar la fuente.'
  } finally {
    if (state === current && current.blocks[blockId] === target) {
      target.loading = false
      render(container)
    }
  }
}

async function analyze(container, event) {
  event?.preventDefault()
  const current = state
  const blockId = current.activeBlock
  const target = current.blocks[blockId]
  const columns = target.sourceType === 'dataset' ? target.preview?.columns ?? [] : target.sqlColumns.map((item) => item.Columna)
  if (!current.accessToken) {
    current.error = 'No se encontró una sesión válida. Inicia sesión de nuevo.'
    render(container)
    return
  }
  if (target.sourceType === 'dataset' && (!target.preview?.dataset_id || target.sheet !== (target.preview.selected_sheet ?? '') || target.headerRow !== target.preview.header_row)) {
    current.error = 'Carga la fuente con la hoja y encabezado seleccionados antes de analizarla.'
    render(container)
    return
  }
  if (target.sourceType === 'sql' && (!target.connectionId || !target.table)) {
    current.error = 'Selecciona una conexión y tabla SQL.'
    render(container)
    return
  }
  const request = {
    block: blockId,
    source_type: target.sourceType,
    ...(target.sourceType === 'dataset'
      ? { dataset_id: target.preview.dataset_id }
      : { connection_id: target.connectionId, schema: target.schema || null, table: target.table }),
    mapping: target.mapping,
    ...(blockId === 'comercial' ? {
      historical_units_m12: target.historicalUnitsM12 || null,
      historical_units_m1: target.historicalUnitsM1 || null,
      historical_sales_m12: target.historicalSalesM12 || null,
      historical_sales_m1: target.historicalSalesM1 || null,
    } : {}),
  }
  target.loading = true
  current.error = ''
  render(container)
  try {
    target.analysis = await requestApi('/api/v1/sellers/analyze', { method: 'POST', token: current.accessToken, body: request })
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo analizar la fuente.'
  } finally {
    if (state === current && current.blocks[blockId] === target) {
      target.loading = false
      render(container)
    }
  }
}

function sourceColumns(target) {
  return target.sourceType === 'dataset' ? target.preview?.columns ?? [] : target.sqlColumns.map((item) => item.Columna)
}

function monthlyChart(title, points, fieldName, coverage) {
  const values = points.map((point) => point[fieldName]).filter((value) => value !== null)
  const panel = element('article', 'sellers-native-panel')
  const heading = element('div', 'sellers-native-panel-heading')
  heading.append(element('h2', '', title), element('span', '', `Cobertura ${coverage}/12 meses`))
  panel.append(heading)
  if (!values.length) {
    panel.append(element('div', 'sellers-native-empty-table', 'No hay una serie disponible. Asigna las columnas mensuales o fecha y valores transaccionales.'))
    return panel
  }
  const min = Math.min(0, ...values)
  const max = Math.max(0, ...values)
  const range = max - min || 1
  const width = 720
  const height = 190
  const chartTop = 15
  const chartBottom = 148
  const chartHeight = chartBottom - chartTop
  const zeroY = chartTop + (max / range) * chartHeight
  const slot = width / Math.max(points.length, 1)
  const barWidth = Math.min(30, slot * .52)
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  svg.setAttribute('class', 'sellers-native-chart')
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`)
  svg.setAttribute('role', 'img')
  svg.setAttribute('aria-label', title)
  const zeroLine = document.createElementNS('http://www.w3.org/2000/svg', 'line')
  zeroLine.setAttribute('x1', '0'); zeroLine.setAttribute('y1', String(zeroY)); zeroLine.setAttribute('x2', String(width)); zeroLine.setAttribute('y2', String(zeroY))
  svg.append(zeroLine)
  points.forEach((point, index) => {
    const value = point[fieldName]
    const x = index * slot + (slot - barWidth) / 2
    const label = document.createElementNS('http://www.w3.org/2000/svg', 'text')
    label.setAttribute('x', String(index * slot + slot / 2)); label.setAttribute('y', '177'); label.setAttribute('text-anchor', 'middle'); label.textContent = point.month
    svg.append(label)
    if (value === null) return
    const barHeight = Math.max((Math.abs(value) / range) * chartHeight, 1)
    const rect = document.createElementNS('http://www.w3.org/2000/svg', 'rect')
    rect.setAttribute('x', String(x)); rect.setAttribute('y', String(value >= 0 ? zeroY - barHeight : zeroY)); rect.setAttribute('width', String(barWidth)); rect.setAttribute('height', String(barHeight)); rect.setAttribute('rx', '3')
    const tip = document.createElementNS('http://www.w3.org/2000/svg', 'title')
    tip.textContent = `${point.month}: ${formatNumber(value)}`
    rect.append(tip)
    svg.append(rect)
  })
  panel.append(svg, element('p', 'sellers-native-chart-note', 'Los meses sin información permanecen vacíos; no se interpretan como cero.'))
  return panel
}

function supplierBars(rows) {
  const topRows = rows.slice(0, 10)
  if (!topRows.length) return null
  const max = Math.max(1, ...topRows.map((row) => Math.abs(Number(row.Compras) || 0)))
  const panel = element('article', 'sellers-native-panel')
  panel.append(element('div', 'sellers-native-panel-heading', ''))
  panel.firstChild.append(element('h2', '', 'Comparativo de compras'), element('span', '', 'Primeros 10 proveedores del ranking'))
  const bars = element('div', 'sellers-native-bars')
  topRows.forEach((row, index) => {
    const value = Number(row.Compras) || 0
    const item = element('div', 'sellers-native-bar-row')
    item.append(element('span', '', String(row.Proveedor ?? 'Sin nombre')))
    const track = element('span', 'sellers-native-bar-track')
    const fill = element('span')
    fill.style.width = `${Math.abs(value) / max * 100}%`
    track.append(fill)
    item.append(track, element('strong', '', formatNumber(value)))
    bars.append(item)
  })
  panel.append(bars)
  return panel
}

function renderResults(container, analysis) {
  if (!analysis) return
  const results = element('section', 'sellers-native-results')
  const heading = element('div', 'sellers-native-results-heading')
  heading.append(element('div'))
  heading.firstChild.append(element('span', 'data-native-kicker', analysis.block === 'comercial' ? 'ANÁLISIS COMERCIAL' : 'ANÁLISIS DE COMPRAS'), element('h2', '', analysis.block === 'comercial' ? 'Indicadores de vendedores' : 'Indicadores de proveedores'), element('p', '', `${analysis.source} · ${analysis.rows.toLocaleString('es')} filas analizadas`))
  heading.append(element('span', 'sellers-native-status', '✓ Cálculo completado'))
  results.append(heading)
  if (analysis.more_rows_available) results.append(feedback('info', 'La consulta SQL llegó al límite de filas. Los indicadores reflejan únicamente las filas leídas.'))
  for (const warning of analysis.warnings) results.append(feedback('info', warning))
  if (analysis.validation.tipos_invalidos.length) results.append(feedback('info', 'Revisa los tipos de datos indicados antes de interpretar el resultado.'))

  if (analysis.block === 'comercial' && analysis.commercial) {
    const { metrics, monthly, ranking } = analysis.commercial
    const kpis = element('div', 'sellers-native-kpis')
    for (const [label, value, note] of [
      ['Unidades vendidas · 12 meses', formatNumber(metrics.units_total, 0), `Cobertura: ${metrics.units_coverage}/12 meses`],
      ['Promedio mensual de unidades', formatNumber(metrics.units_average, 1), ''],
      ['Ventas netas · 12 meses', formatNumber(metrics.sales_total), `Cobertura: ${metrics.sales_coverage}/12 meses`],
      ['Promedio mensual neto', formatNumber(metrics.sales_average), ''],
    ]) {
      const card = element('article', 'sellers-native-kpi')
      card.append(element('span', '', label), element('strong', '', value))
      if (note) card.append(element('small', '', note))
      kpis.append(card)
    }
    results.append(kpis)
    const chartGrid = element('div', 'sellers-native-chart-grid')
    chartGrid.append(monthlyChart('Unidades por mes', monthly, 'units', metrics.units_coverage), monthlyChart('Ventas netas por mes', monthly, 'net_sales', metrics.sales_coverage))
    results.append(chartGrid)
    const panel = element('article', 'sellers-native-panel')
    panel.append(element('div', 'sellers-native-panel-heading', ''))
    panel.firstChild.append(element('h2', '', 'Ventas por vendedor'), element('span', '', 'Hasta 20 vendedores'))
    panel.append(dataTable(Object.keys(ranking[0] ?? {}), ranking, { emptyText: 'No hay datos de ranking disponibles con el mapeo actual.' }))
    results.append(panel)
  } else if (analysis.block === 'proveedores' && analysis.suppliers) {
    const { metrics, ranking } = analysis.suppliers
    const kpis = element('div', 'sellers-native-kpis sellers-native-kpis--three')
    for (const [label, value] of [
      ['Compras registradas', metrics.purchases_total],
      ['Unidades compradas', metrics.units_total],
      ['Proveedores con actividad', metrics.active_suppliers],
    ]) {
      const item = element('article', 'sellers-native-kpi')
      item.append(element('span', '', label), element('strong', '', formatNumber(value, 0)))
      kpis.append(item)
    }
    results.append(kpis)
    const bars = supplierBars(ranking)
    if (bars) results.append(bars)
    const panel = element('article', 'sellers-native-panel')
    panel.append(element('div', 'sellers-native-panel-heading', ''))
    panel.firstChild.append(element('h2', '', 'Compras por proveedor'), element('span', '', 'Hasta 20 proveedores'))
    panel.append(dataTable(Object.keys(ranking[0] ?? {}), ranking, { emptyText: 'No hay datos de ranking disponibles con el mapeo actual.' }))
    results.append(panel)
  }

  const indicators = element('article', 'sellers-native-panel')
  indicators.append(element('div', 'sellers-native-panel-heading', ''))
  indicators.firstChild.append(element('h2', '', 'Indicadores y calidad de mapeo'))
  const indicatorList = element('div', 'sellers-native-indicators')
  for (const item of analysis.indicators) {
    const row = element('div', `sellers-native-indicator${item.habilitado ? ' sellers-native-indicator--ready' : ''}`)
    row.append(element('span', '', item.habilitado ? 'Disponible' : 'Pendiente'), element('strong', '', item.indicador), element('small', '', item.motivo))
    indicatorList.append(row)
  }
  indicators.append(indicatorList)
  results.append(indicators)
  container.append(results)
}

function render(container) {
  container.replaceChildren()
  const current = block()
  const header = element('header', 'data-native-heading')
  header.append(element('p', 'data-native-eyebrow', 'AREX 2.0 · OPERACIÓN'), element('h1', '', 'Vendedores y proveedores'), element('p', '', 'Indicadores comerciales y de compras calculados en Python a partir de fuentes reales.'))
  container.append(header)
  const tabs = element('nav', 'sellers-native-tabs')
  tabs.setAttribute('aria-label', 'Tipo de análisis')
  for (const [id, label] of Object.entries(blockLabels)) tabs.append(button(label, `sellers-native-tab${state.activeBlock === id ? ' sellers-native-tab--active' : ''}`, () => {
    state.activeBlock = id
    state.error = ''
    render(container)
    if (block().sourceType === 'sql' && block().connectionId && !block().catalog) void loadCatalog(container, id)
  }))
  container.append(tabs)

  const card = element('section', 'data-native-card sellers-native-source')
  card.append(element('span', 'data-native-kicker', 'FUENTE'), element('h2', '', state.activeBlock === 'comercial' ? 'Ventas y actividad comercial' : 'Compras y actividad de proveedores'))
  const sourceToggle = element('div', 'sellers-native-source-toggle')
  sourceToggle.append(button('Archivo', `sellers-native-source-tab${current.sourceType === 'dataset' ? ' sellers-native-source-tab--active' : ''}`, () => changeSource(container, 'dataset')))
  sourceToggle.append(button('Conexión SQL', `sellers-native-source-tab${current.sourceType === 'sql' ? ' sellers-native-source-tab--active' : ''}`, () => changeSource(container, 'sql')))
  card.append(sourceToggle)

  if (current.sourceType === 'dataset') renderFileSource(container, current, card)
  else renderSqlSource(container, current, card)
  if (current.sourceError) card.append(feedback('error', current.sourceError))

  const columns = sourceColumns(current)
  if (current.fields.length && columns.length) renderMapping(container, current, columns, card)
  const form = document.createElement('form')
  if (state.activeBlock === 'comercial' && columns.length) renderHistoricalFields(container, current, columns, form)
  form.append(button(current.loading ? 'Analizando…' : 'Analizar fuente', 'data-native-button', null, { type: 'submit', disabled: current.loading || !current.fields.length || !columns.length || (current.sourceType === 'dataset' && !current.preview) || (current.sourceType === 'sql' && !current.table) }))
  form.addEventListener('submit', (event) => { void analyze(container, event) })
  card.append(form)
  if (current.preview?.preview.length) {
    const preview = element('details', 'sellers-native-preview')
    preview.append(element('summary', '', `Ver muestra real de la fuente (${Math.min(5, current.preview.preview.length)} filas)`))
    preview.append(dataTable(Object.keys(current.preview.preview[0] ?? {}), current.preview.preview.slice(0, 5)))
    card.append(preview)
  }
  if (current.sqlColumns.length) {
    const metadata = element('details', 'sellers-native-preview')
    metadata.append(element('summary', '', 'Metadatos de columnas de la tabla SQL'))
    metadata.append(dataTable(['Columna', 'Tipo de dato'], current.sqlColumns.slice(0, 100)))
    card.append(metadata)
  }
  container.append(card)
  if (state.error) container.append(feedback('error', state.error))
  if (current.analysis) renderResults(container, current.analysis)
  else if (!state.error) {
    const empty = element('section', 'data-native-empty')
    empty.append(element('span', 'data-native-empty-icon', '◈'), element('h2', '', 'Preparado para analizar datos reales'), element('p', '', 'Selecciona una fuente, revisa el mapeo y ejecuta el análisis. No se mostrarán cifras hasta que el backend procese una fuente válida.'))
    container.append(empty)
  }
}

function changeSource(container, sourceType) {
  const current = block()
  if (current.sourceType === sourceType) return
  if (sourceType === 'sql') void deleteDataset(current.preview?.dataset_id, state.accessToken)
  current.sourceType = sourceType
  current.file = null
  current.preview = null
  current.fields = []
  current.mapping = {}
  current.mappingSourceKey = ''
  current.sqlColumns = []
  current.analysis = null
  current.sourceError = ''
  render(container)
  if (sourceType === 'sql' && current.connectionId) void loadCatalog(container, state.activeBlock)
}

function renderFileSource(container, current, card) {
  const inputLabel = element('label', 'data-native-file')
  const input = textInput({ name: 'file', type: 'file' })
  input.accept = '.csv,.xlsx,.xlsm'
  input.className = 'data-native-file-input'
  input.disabled = current.loading
  input.addEventListener('change', () => {
    const oldDatasetId = current.preview?.dataset_id
    current.file = input.files?.[0] ?? null
    current.preview = null
    current.fields = []
    current.mapping = {}
    current.mappingSourceKey = ''
    current.analysis = null
    void deleteDataset(oldDatasetId, state.accessToken)
    state.error = ''
    render(container)
  })
  inputLabel.append(element('span', 'data-native-file-mark', '▤'))
  const copy = element('span', 'data-native-file-copy')
  copy.append(element('strong', '', current.file?.name ?? 'Selecciona un archivo CSV o Excel'), element('small', '', 'CSV, XLSX o XLSM · carga temporal'))
  inputLabel.append(copy, element('span', 'data-native-file-action', 'Examinar'), input)
  card.append(inputLabel)
  if (current.preview?.sheets.length) {
    const sheet = selectInput('sheet', current.preview.sheets, current.sheet)
    sheet.addEventListener('change', () => { current.sheet = sheet.value; current.analysis = null; render(container) })
    card.append(field('Hoja Excel', sheet, 'native-field'))
  }
  const header = textInput({ name: 'header-row', value: current.headerRow, type: 'number', min: 1, max: 50 })
  header.addEventListener('change', () => { current.headerRow = Number(header.value) || 1; current.analysis = null; render(container) })
  card.append(field('Fila de encabezado', header, 'native-field'))
  card.append(button(current.loading ? 'Leyendo archivo…' : current.preview ? 'Actualizar fuente' : 'Leer archivo', 'data-native-button data-native-button--outline', () => { void uploadSource(container) }, { disabled: !current.file || current.loading }))
  card.append(element('p', 'data-native-privacy', 'El archivo se analiza en memoria temporal y se elimina al salir o vencer la sesión.'))
  if (current.preview) card.append(element('p', 'data-native-privacy', `Fuente preparada: ${current.preview.filename} · ${current.preview.rows.toLocaleString('es')} filas.`))
}

function renderSqlSource(container, current, card) {
  if (!state.connections.length) {
    const empty = element('div', 'related-native-empty')
    empty.append(element('span', '', 'No hay conexiones activas. '))
    const link = element('a', '', 'Abre Configuraciones para conectar')
    link.href = '#/configuraciones'
    empty.append(link)
    card.append(empty)
  } else {
    const connection = selectInput('connection', state.connections.map((item) => ({ value: item.connection_id, label: `${item.label} · ${item.motor}` })), current.connectionId, { placeholder: 'Selecciona una conexión' })
    connection.addEventListener('change', () => {
      current.connectionId = connection.value
      current.schema = ''
      current.table = ''
      current.catalog = null
      current.sqlColumns = []
      current.fields = []
      current.mapping = {}
      current.mappingSourceKey = ''
      current.analysis = null
      render(container)
      if (current.connectionId) void loadCatalog(container, state.activeBlock)
    })
    card.append(field('Conexión existente', connection, 'native-field'))
    if (current.catalog?.schemas.length) {
      const schema = selectInput('schema', [{ value: '', label: 'Predeterminado' }, ...current.catalog.schemas.map((name) => ({ value: name, label: name }))], current.schema)
      schema.addEventListener('change', () => {
        current.schema = schema.value
        current.table = ''
        current.sqlColumns = []
        current.fields = []
        current.mapping = {}
        current.mappingSourceKey = ''
        current.analysis = null
        void loadCatalog(container, state.activeBlock)
      })
      card.append(field('Esquema', schema, 'native-field'))
    }
    const table = selectInput('table', (current.catalog?.tables ?? []).map((item) => ({ value: item.name, label: `${item.name} · ${item.kind === 'view' ? 'vista' : 'tabla'}` })), current.table, { placeholder: 'Selecciona tabla o vista' })
    table.addEventListener('change', () => {
      current.table = table.value
      current.sqlColumns = []
      current.fields = []
      current.mapping = {}
      current.mappingSourceKey = ''
      current.analysis = null
      if (current.table) void loadColumns(container, state.activeBlock)
      else render(container)
    })
    card.append(field('Tabla o vista', table, 'native-field'))
    card.append(element('p', 'data-native-privacy', 'Se consultan solo columnas mapeadas y un máximo de 5.000 filas; las credenciales se gestionan en Tablas relacionadas.'))
  }
  if (state.connectionsError) card.append(feedback('error', state.connectionsError))
}

function renderMapping(container, current, columns, card) {
  const mapping = element('section', 'sellers-native-mapping')
  const heading = element('div', 'sellers-native-mapping-heading')
  heading.append(element('div'))
  heading.firstChild.append(element('span', 'data-native-kicker', 'CONFIGURACIÓN'), element('h2', '', 'Mapeo de campos'))
  heading.append(element('span', '', `${columns.length} columnas disponibles`))
  mapping.append(heading)
  const grid = element('div', 'sellers-native-mapping-grid')
  for (const item of current.fields) {
    const select = selectInput(item.key, [{ value: '', label: '— Sin asignar —' }, ...columns.map((column) => ({ value: column, label: column }))], current.mapping[item.key] ?? '')
    select.addEventListener('change', () => {
      current.mapping = { ...current.mapping, [item.key]: select.value || null }
      current.analysis = null
      render(container)
    })
    const control = field(item.label, select, 'native-field')
    control.append(element('small', '', `${item.level} · ${item.type}`))
    grid.append(control)
  }
  mapping.append(grid)
  card.append(mapping)
}

function renderHistoricalFields(container, current, columns, form) {
  const history = element('section', 'sellers-native-history')
  history.append(element('div', '', ''))
  history.firstChild.append(element('strong', '', 'Histórico mensual opcional'), element('small', '', 'Mapea los extremos M.12 y M.1; el motor detecta los meses intermedios según sus nombres.'))
  const grid = element('div', 'sellers-native-history-grid')
  for (const [key, label] of monthFields) {
    const select = selectInput(key, [{ value: '', label: 'Sin histórico' }, ...columns.map((column) => ({ value: column, label: column }))], current[key])
    select.addEventListener('change', () => { current[key] = select.value; current.analysis = null; render(container) })
    grid.append(field(label, select, 'native-field'))
  }
  history.append(grid)
  form.append(history)
}

export function renderSellers(container, accessToken) {
  bindAgent('vendedores', () => ({ source: block().sourceType === 'sql' ? null : block().preview ?? undefined, mapping: { ...block().mapping,
    historical_units_m12: block().historicalUnitsM12 || null, historical_units_m1: block().historicalUnitsM1 || null,
    historical_sales_m12: block().historicalSalesM12 || null, historical_sales_m1: block().historicalSalesM1 || null },
    tab: state.activeBlock }), {
    'dataset-updated': result => {
      const target = block()
      if (target.sourceType !== 'dataset' || target.preview?.dataset_id !== result.dataset_id) return
      Object.assign(target.preview, result)
      const refresh = Boolean(target.analysis)
      target.analysis = null
      for (const [role, column] of Object.entries(target.mapping)) {
        if (!result.columns.includes(column)) target.mapping[role] = null
      }
      if (refresh) void analyze(container)
      else render(container)
    },
  })
  state.accessToken = accessToken
  render(container)
  if (!state.initialized) {
    state.initialized = true
    void loadConnections(container)
  }
}

export function disposeSellers() {
  unbindAgent()
  const previous = state
  state = emptyState()
  for (const blockId of Object.keys(previous.blocks)) void deleteDataset(previous.blocks[blockId].preview?.dataset_id, previous.accessToken)
}
