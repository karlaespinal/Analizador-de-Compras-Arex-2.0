import { bindAgent, unbindAgent } from '../services/agent.js'
import { getActiveCompanyId } from '../services/active-company.js'
import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { requestApi, uploadFile } from '../services/api-client.js'
import { driveInfo, drivePanel, refreshDrive, commitDrive } from './google-drive.js'

const emptyFields = () => ({ date: '', article: '', quantity: '' })
const views = [
  ['trends', 'Tendencias'],
  ['low_rotation', 'Baja rotación'],
  ['peaks', 'Picos de venta'],
  ['purchase_zone', 'Zona de compra'],
]

function emptyState() {
  return {
    accessToken: '', initialized: false, sourceType: 'dataset', file: null, preview: null,
    sheet: '', headerRow: 1, uploadBusy: false, connections: [], connectionId: '', schema: '',
    catalog: null, table: '', sqlColumns: [], connectionError: '', fields: emptyFields(),
    threshold: 2, windowDays: 30, coverageDays: 30, analysis: null, analysisRequest: null,
    activeView: 'trends', busy: false, refreshing: false, inFlight: false, error: '',
    updatedAt: '', refreshTimer: undefined, catalogController: undefined,
  }
}

let state = emptyState()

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

async function loadColumns(current, container) {
  if (!current.connectionId || !current.table) return
  try {
    const result = await requestApi(connectionPath(current.connectionId, `/tables/${encodeURIComponent(current.table)}/columns${schemaQuery(current.schema)}`), { token: current.accessToken })
    if (state === current) {
      current.sqlColumns = result.columns ?? []
      if (container) render(container)
    }
  } catch (error) {
    if (state !== current) return
    current.connectionError = error instanceof Error ? error.message : 'No se pudieron consultar las columnas SQL.'
    if (container) render(container)
    else throw error
  }
}

async function loadCatalog(container) {
  const current = state
  if (!current.connectionId) return
  current.catalogController?.abort()
  const controller = new AbortController()
  current.catalogController = controller
  current.connectionError = ''
  current.catalog = null
  render(container)
  try {
    const catalog = await requestApi(connectionPath(current.connectionId, `/catalog${schemaQuery(current.schema)}`), { token: current.accessToken, signal: controller.signal })
    if (state !== current || controller.signal.aborted || current.sourceType !== 'sql') return
    current.catalog = catalog
    const names = catalog.tables.map((item) => item.name)
    current.table = names.includes(current.table) ? current.table : names[0] ?? ''
    if (current.table) await loadColumns(current)
  } catch (error) {
    if (state === current && !controller.signal.aborted) current.connectionError = error instanceof Error ? error.message : 'No se pudo consultar el catálogo SQL.'
  } finally {
    if (state === current && !controller.signal.aborted) render(container)
  }
}

async function loadConnections(container) {
  const current = state
  try {
    const connections = await requestApi('/api/v1/related-tables/connections', { token: current.accessToken })
    if (state !== current) return
    current.connections = connections
    if (connections.length && !connections.some((item) => item.connection_id === current.connectionId)) current.connectionId = connections[0].connection_id
    if (current.connectionId && current.sourceType === 'sql') await loadCatalog(container)
    else render(container)
  } catch (error) {
    if (state === current) {
      current.connectionError = error instanceof Error ? error.message : 'No se pudieron consultar las conexiones SQL.'
      render(container)
    }
  }
}

function clearRefresh() {
  if (state.refreshTimer) window.clearInterval(state.refreshTimer)
  state.refreshTimer = undefined
}

function configureRefresh(container) {
  clearRefresh()
  const delay = state.analysisRequest?.source_type === 'sql' ? 30000 : 0
  if (!delay) return
  state.refreshTimer = window.setInterval(() => {
    if (state.analysisRequest) void executeAnalysis(container, state.analysisRequest, true)
  }, delay)
}

async function executeAnalysis(container, request, automatic = false) {
  const current = state
  if (!current.accessToken || current.inFlight) return
  current.inFlight = true
  if (automatic) current.refreshing = true
  else current.busy = true
  current.error = ''
  render(container)
  const previous = current.preview
  let candidate
  try {
    if (automatic && previous?.provenance?.drive?.id) {
      candidate = await refreshDrive(current.accessToken, previous)
      if (state !== current || current.analysisRequest !== request) return
      if (candidate) request = { ...request, dataset_id: candidate.dataset_id }
      else if (current.analysis) {
        current.updatedAt = new Date().toLocaleTimeString('es-ES')
        return
      }
    }
    const result = await requestApi('/api/v1/live/analyze', { method: 'POST', token: current.accessToken, body: request })
    if (state !== current || current.preview !== previous || !current.analysisRequest) return
    if (candidate) {
      await commitDrive(current.accessToken, candidate)
      if (state !== current || current.preview !== previous) return
      current.preview = candidate
      current.analysisRequest = request
      void deleteDataset(previous.dataset_id, current.accessToken)
    }
    current.analysis = result
    current.fields = result.fields
    current.updatedAt = new Date().toLocaleTimeString('es-ES')
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo analizar la fuente.'
  } finally {
    if (candidate && current.preview !== candidate) void deleteDataset(candidate.dataset_id, current.accessToken)
    if (state === current) {
      current.inFlight = false
      current.busy = false
      current.refreshing = false
      if (automatic && current.preview?.provenance?.drive) configureRefresh(container)
      render(container)
    }
  }
}

async function processFile(container) {
  const current = state
  if (!current.file || !current.accessToken) {
    current.error = 'Selecciona un archivo CSV o Excel para continuar.'
    render(container)
    return
  }
  const oldDatasetId = current.preview?.dataset_id
  current.uploadBusy = true
  current.error = ''
  current.analysis = null
  current.analysisRequest = null
  clearRefresh()
  render(container)
  try {
    const preview = await uploadFile('/api/v1/data/preview', current.file, { company_id: getActiveCompanyId(),
      sheet: current.sheet || undefined,
      header_row: current.headerRow,
    }, current.accessToken)
    if (state !== current) {
      await deleteDataset(preview.dataset_id, current.accessToken)
      return
    }
    current.preview = preview
    current.sheet = preview.selected_sheet ?? ''
    current.headerRow = preview.header_row
    current.fields = emptyFields()
    if (oldDatasetId && oldDatasetId !== preview.dataset_id) void deleteDataset(oldDatasetId, current.accessToken)
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo procesar el archivo.'
  } finally {
    if (state === current) {
      current.uploadBusy = false
      render(container)
    }
  }
}

function changeSource(container, sourceType) {
  const current = state
  if (current.sourceType === sourceType) return
  if (sourceType === 'sql') {
    void deleteDataset(current.preview?.dataset_id, current.accessToken)
    current.preview = null
    current.file = null
  } else {
    current.catalogController?.abort()
    current.catalog = null
    current.sqlColumns = []
  }
  current.sourceType = sourceType
  current.analysis = null
  current.analysisRequest = null
  current.fields = emptyFields()
  current.error = ''
  clearRefresh()
  render(container)
  if (sourceType === 'sql' && current.connectionId) void loadCatalog(container)
}

function updateField(container, key, value) {
  state.fields = { ...state.fields, [key]: value }
  state.analysisRequest = null
  state.analysis = null
  clearRefresh()
  render(container)
}

async function submitAnalysis(container, event) {
  event.preventDefault()
  const current = state
  const selectedFields = Object.values(current.fields).filter(Boolean).length
  if (selectedFields !== 0 && selectedFields !== 3) {
    current.error = 'Asigna las tres columnas de fecha, artículo y cantidad, o deja las tres en detección automática.'
    render(container)
    return
  }
  let request
  if (current.sourceType === 'dataset') {
    if (!current.preview?.dataset_id || current.sheet !== (current.preview.selected_sheet ?? '') || current.headerRow !== current.preview.header_row) {
      current.error = 'Procesa el archivo con la hoja y fila de encabezado seleccionadas antes del análisis.'
      render(container)
      return
    }
    request = {
      source_type: 'dataset',
      dataset_id: current.preview.dataset_id,
      umbral_pico: current.threshold,
      ventana_dias: current.windowDays,
      dias_cobertura: current.coverageDays,
    }
  } else {
    if (!current.connectionId || !current.table) {
      current.error = 'Selecciona una conexión y una tabla o vista de ventas.'
      render(container)
      return
    }
    request = {
      source_type: 'sql',
      connection_id: current.connectionId,
      schema: current.schema || null,
      table: current.table,
      umbral_pico: current.threshold,
      ventana_dias: current.windowDays,
      dias_cobertura: current.coverageDays,
    }
  }
  if (selectedFields === 3) {
    request.date_column = current.fields.date
    request.article_column = current.fields.article
    request.quantity_column = current.fields.quantity
  }
  current.analysisRequest = request
  await executeAnalysis(container, request)
  if (state === current) configureRefresh(container)
}

function chart(points) {
  if (!points.length) return feedback('info', 'No hay ventas válidas para graficar.')
  const width = 760
  const height = 220
  const padding = 22
  const max = Math.max(1, ...points.map((point) => point.units))
  const coordinates = points.map((point, index) => {
    const x = padding + (index * (width - padding * 2)) / Math.max(points.length - 1, 1)
    const y = height - padding - (point.units / max) * (height - padding * 2)
    return `${x},${y}`
  }).join(' ')
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  svg.setAttribute('class', 'live-native-chart')
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`)
  svg.setAttribute('role', 'img')
  svg.setAttribute('aria-label', 'Unidades vendidas por día')
  const xAxis = document.createElementNS('http://www.w3.org/2000/svg', 'line')
  xAxis.setAttribute('x1', String(padding)); xAxis.setAttribute('y1', String(height - padding)); xAxis.setAttribute('x2', String(width - padding)); xAxis.setAttribute('y2', String(height - padding))
  const yAxis = document.createElementNS('http://www.w3.org/2000/svg', 'line')
  yAxis.setAttribute('x1', String(padding)); yAxis.setAttribute('y1', String(padding)); yAxis.setAttribute('x2', String(padding)); yAxis.setAttribute('y2', String(height - padding))
  const line = document.createElementNS('http://www.w3.org/2000/svg', 'polyline')
  line.setAttribute('points', coordinates)
  svg.append(xAxis, yAxis, line)
  const labels = element('div', 'live-native-chart-labels')
  labels.append(element('span', '', points[0].date.slice(0, 10)), element('span', '', points[points.length - 1].date.slice(0, 10)))
  const wrapper = element('div', 'live-native-chart-wrap')
  wrapper.append(svg, labels)
  return wrapper
}

function renderResults(container) {
  const current = state
  const analysis = current.analysis
  if (!analysis) return
  const results = element('section', 'live-native-results')
  const heading = element('div', 'data-native-preview-heading')
  heading.append(element('div'))
  heading.firstChild.append(element('span', 'data-native-kicker', 'RESULTADOS REALES'), element('h2', '', 'Resumen comercial'), element('p', '', `${analysis.source} · ${analysis.source_rows.toLocaleString('es')} filas leídas · actualizado ${current.updatedAt || 'ahora'}`))
  heading.append(button(current.refreshing ? 'Actualizando…' : current.preview?.provenance?.drive?.id ? 'Actualizar datos' : 'Actualizar', 'data-native-button data-native-button--outline', () => {
    if (current.analysisRequest) void executeAnalysis(container, current.analysisRequest, true)
  }, { disabled: current.refreshing || current.busy }))
  results.append(heading)
  if (analysis.more_rows_available) results.append(feedback('info', `La consulta SQL contiene más registros; el análisis usa las ${analysis.limits.sql_rows.toLocaleString('es')} filas más recientes.`))
  const summary = element('div', 'live-native-kpis')
  const kpis = [
    ['Unidades vendidas', String(analysis.summary.unidades), `Última venta: ${analysis.summary.ultima_venta}`],
    ['Artículos', analysis.summary.articulos.toLocaleString('es'), 'Con ventas registradas'],
    ['Picos detectados', analysis.summary.picos.toLocaleString('es'), 'Señales estadísticas'],
    ['Baja rotación', analysis.summary.baja_rotacion.toLocaleString('es'), 'Actividad reducida'],
  ]
  for (const [label, value, note] of kpis) {
    const card = element('article', 'live-native-kpi')
    card.append(element('span', '', label), element('strong', '', value), element('small', '', note))
    summary.append(card)
  }
  results.append(summary)
  if (analysis.summary.picos > 0) results.append(feedback('info', 'Se detectaron picos de venta. Valida estas señales comercialmente; no son recomendaciones automáticas de compra.'))
  const chartCard = element('section', 'data-native-card live-native-panel')
  chartCard.append(element('div', 'data-native-preview-heading'))
  chartCard.firstChild.append(element('div'))
  chartCard.firstChild.firstChild.append(element('span', 'data-native-kicker', 'ACTIVIDAD'), element('h2', '', 'Unidades por día'))
  chartCard.firstChild.append(element('span', '', `Hasta ${analysis.limits.chart_days} días visibles`))
  chartCard.append(chart(analysis.daily_series))
  results.append(chartCard)

  const tableCard = element('section', 'data-native-card live-native-panel')
  const tabs = element('nav', 'live-native-tabs')
  tabs.setAttribute('aria-label', 'Resultados del análisis')
  for (const [view, label] of views) tabs.append(button(label, `live-native-tab${current.activeView === view ? ' live-native-tab--active' : ''}`, () => {
    current.activeView = view
    render(container)
  }))
  tableCard.append(tabs)
  tableCard.append(dataTable(Object.keys(analysis[current.activeView][0] ?? {}), analysis[current.activeView], { emptyText: 'No hay registros para mostrar en esta vista.' }))
  if (analysis[current.activeView].length >= analysis.limits.result_rows) tableCard.append(element('p', 'data-native-footnote', `Esta vista está limitada a ${analysis.limits.result_rows} registros.`))
  results.append(tableCard)
  container.append(results)
}

function render(container) {
  container.replaceChildren()
  const header = element('header', 'data-native-heading')
  header.append(element('p', 'data-native-eyebrow', 'AREX 2.0 · MONITOREO COMERCIAL'), element('h1', '', 'En vivo'), element('p', '', 'Analiza ventas, cambios de tendencia y señales de abastecimiento con tus datos reales.'))
  container.append(header)
  if (!state.inFlight && !state.uploadBusy) drivePanel(container, state.accessToken, 'En vivo', copy => {
    const previous = state.preview
    clearRefresh()
    state.catalogController?.abort()
    const mapping = copy.mapping ?? {}
    const fields = { date: mapping.fecha_venta, article: mapping.codigo || mapping.descripcion, quantity: mapping.unidades_venta }
    Object.assign(state, { sourceType: 'dataset', preview: copy, file: null, sheet: copy.selected_sheet ?? '',
      headerRow: copy.header_row, fields: Object.values(fields).every(Boolean) ? fields : emptyFields(),
      analysis: null, analysisRequest: null, error: '', updatedAt: '' })
    if (previous) void deleteDataset(previous.dataset_id, state.accessToken)
    render(container)
  }, state.preview, { changed: () => { configureRefresh(container); render(container) } })
  const card = element('section', 'data-native-card live-native-source')
  card.append(element('span', 'data-native-kicker', 'FUENTE DE VENTAS'), element('h2', '', '¿Qué datos quieres analizar?'))
  const toggles = element('div', 'live-native-source-toggle')
  toggles.append(button('Archivo CSV / Excel', `live-native-tab${state.sourceType === 'dataset' ? ' live-native-tab--active' : ''}`, () => changeSource(container, 'dataset')))
  toggles.append(button('Conexión SQL', `live-native-tab${state.sourceType === 'sql' ? ' live-native-tab--active' : ''}`, () => changeSource(container, 'sql')))
  card.append(toggles)

  if (state.sourceType === 'dataset') {
    const sourceFields = element('div', 'live-native-fields')
    const fileLabel = element('label', 'data-native-file')
    const input = textInput({ name: 'file', type: 'file' })
    input.accept = '.csv,.xlsx,.xlsm'
    input.className = 'data-native-file-input'
    input.disabled = state.uploadBusy
    input.addEventListener('change', () => {
      void deleteDataset(state.preview?.dataset_id, state.accessToken)
      state.file = input.files?.[0] ?? null
      state.preview = null
      state.sheet = ''
      state.headerRow = 1
      state.analysis = null
      state.analysisRequest = null
      state.error = ''
      clearRefresh()
      render(container)
    })
    fileLabel.append(element('span', 'data-native-file-mark', '▤'))
    const fileCopy = element('span', 'data-native-file-copy')
    fileCopy.append(element('strong', '', state.file?.name ?? state.preview?.filename ?? 'Seleccionar archivo'), element('small', '', 'CSV, XLSX o XLSM · carga temporal · límite del backend'))
    fileLabel.append(fileCopy, element('span', 'data-native-file-action', 'Examinar'), input)
    sourceFields.append(fileLabel)
    if (state.preview?.sheets.length) {
      const sheet = selectInput('sheet', state.preview.sheets, state.sheet)
      sheet.addEventListener('change', () => { state.sheet = sheet.value; state.analysis = null; state.analysisRequest = null; clearRefresh(); render(container) })
      sourceFields.append(field('Hoja Excel', sheet, 'native-field'))
    }
    const headerRow = textInput({ name: 'header-row', value: state.headerRow, type: 'number', min: 1, max: 50, required: true })
    headerRow.disabled = Boolean(state.preview?.provenance?.drive)
    headerRow.addEventListener('input', () => { state.headerRow = Number(headerRow.value) || 1; state.analysis = null; state.analysisRequest = null })
    sourceFields.append(field('Fila de encabezado', headerRow, 'native-field'))
    if (!state.preview?.provenance?.drive) sourceFields.append(button(state.uploadBusy ? 'Procesando…' : state.preview ? 'Procesar selección' : 'Procesar archivo', 'data-native-button data-native-button--outline', () => { void processFile(container) }, { disabled: !state.file || state.uploadBusy }))
    else {
      card.append(feedback('info', driveInfo(state.preview) + ' · Actualización manual.' +
        ' Usa una fila por venta, con fecha, artículo y cantidad vendida.'))
    }
    if (state.preview) sourceFields.append(element('p', 'data-native-privacy', `${state.preview.filename} · ${state.preview.rows.toLocaleString('es')} filas · fuente temporal.`))
    card.append(sourceFields)
  } else {
    const sqlFields = element('div', 'live-native-fields')
    if (state.connections.length) {
      const connection = selectInput('connection', state.connections.map((item) => ({ value: item.connection_id, label: item.label })), state.connectionId, { placeholder: 'Selecciona conexión' })
      connection.addEventListener('change', () => {
        state.connectionId = connection.value
        state.schema = ''
        state.table = ''
        state.fields = emptyFields()
        state.analysis = null
        state.analysisRequest = null
        clearRefresh()
        render(container)
        if (state.connectionId) void loadCatalog(container)
      })
      sqlFields.append(field('Conexión activa', connection, 'native-field'))
      if (state.catalog?.schemas.length) {
        const schema = selectInput('schema', [{ value: '', label: 'Esquema predeterminado' }, ...state.catalog.schemas.map((name) => ({ value: name, label: name }))], state.schema)
        schema.addEventListener('change', () => {
          state.schema = schema.value
          state.table = ''
          state.fields = emptyFields()
          state.analysis = null
          state.analysisRequest = null
          clearRefresh()
          void loadCatalog(container)
        })
        sqlFields.append(field('Esquema', schema, 'native-field'))
      }
      const table = selectInput('table', (state.catalog?.tables ?? []).map((item) => ({ value: item.name, label: `${item.name}${item.kind === 'view' ? ' · vista' : ''}` })), state.table, { placeholder: 'Selecciona tabla' })
      table.addEventListener('change', () => {
        state.table = table.value
        state.fields = emptyFields()
        state.analysis = null
        state.analysisRequest = null
        clearRefresh()
        if (state.table) void loadColumns(state, container)
        else render(container)
      })
      sqlFields.append(field('Tabla o vista', table, 'native-field'))
      if (!state.catalog && !state.connectionError) sqlFields.append(element('p', 'data-native-privacy', 'Consultando el catálogo SQL…'))
      if (state.table) sqlFields.append(element('p', 'data-native-privacy', 'Solo lectura · se consultan como máximo 5.000 filas recientes por actualización.'))
    } else {
      const empty = element('div', 'related-native-empty')
      empty.append(element('span', '', 'Abre primero una conexión SQL en '))
      const link = element('a', '', 'Configuraciones')
      link.href = '#/configuraciones'
      empty.append(link)
      sqlFields.append(empty)
    }
    if (state.connectionError) sqlFields.append(feedback('error', state.connectionError))
    card.append(sqlFields)
  }

  const columns = state.sourceType === 'dataset'
    ? (state.preview?.dataset_id && state.sheet === (state.preview.selected_sheet ?? '') && state.headerRow === state.preview.header_row ? state.preview.columns : [])
    : state.sqlColumns.map((column) => column.Columna)
  if (columns.length) {
    const mapping = element('section', 'live-native-mapping')
    mapping.append(element('span', 'data-native-kicker', 'ASIGNACIÓN DE CAMPOS'), element('h2', '', 'Revisa las columnas de análisis'))
    const grid = element('div', 'live-native-settings')
    for (const [key, label] of [['date', 'Fecha de venta'], ['article', 'Código o artículo'], ['quantity', 'Cantidad vendida']]) {
      const select = selectInput(key, [{ value: '', label: 'Detectar automáticamente' }, ...columns.map((column) => ({ value: column, label: column }))], state.fields[key])
      select.addEventListener('change', () => updateField(container, key, select.value))
      grid.append(field(label, select, 'native-field'))
    }
    mapping.append(grid)
    card.append(mapping)
  }

  const settings = element('div', 'live-native-settings')
  const threshold = selectInput('threshold', [1, 1.5, 2, 2.5, 3, 3.5, 4].map((value) => ({ value: String(value), label: `${value.toFixed(1)} desviaciones` })), String(state.threshold))
  threshold.addEventListener('change', () => { state.threshold = Number(threshold.value); state.analysis = null; state.analysisRequest = null; clearRefresh(); render(container) })
  settings.append(field('Sensibilidad de picos', threshold, 'native-field'))
  const windowDays = selectInput('window-days', [7, 14, 30, 60, 90].map((value) => ({ value: String(value), label: `${value} días` })), String(state.windowDays))
  windowDays.addEventListener('change', () => { state.windowDays = Number(windowDays.value); state.analysis = null; state.analysisRequest = null; clearRefresh(); render(container) })
  settings.append(field('Periodo de comparación', windowDays, 'native-field'))
  const coverage = selectInput('coverage', [7, 14, 30, 60, 90, 120].map((value) => ({ value: String(value), label: `${value} días` })), String(state.coverageDays))
  coverage.addEventListener('change', () => { state.coverageDays = Number(coverage.value); state.analysis = null; state.analysisRequest = null; clearRefresh(); render(container) })
  settings.append(field('Cobertura objetivo', coverage, 'native-field'))
  settings.append(button(state.busy ? 'Analizando…' : 'Analizar ventas', 'data-native-button', null, { type: 'submit', disabled: state.busy || state.uploadBusy || (state.sourceType === 'dataset' && !state.preview) || (state.sourceType === 'sql' && !state.table) }))
  const form = document.createElement('form')
  form.addEventListener('submit', (event) => { void submitAnalysis(container, event) })
  form.append(settings)
  card.append(form)
  card.append(element('p', 'data-native-privacy', 'Los cálculos se ejecutan en Python; SQL se consulta en modo solo lectura y limita cada actualización a 5.000 filas.'))
  if (state.error) card.append(feedback('error', state.error))
  container.append(card)
  renderResults(container)
}

export function renderLive(container, accessToken) {
  bindAgent('en-vivo', () => ({ source: state.sourceType === 'sql' ? null : state.preview ?? undefined, mapping: {
    date_column: state.fields.date || null, article_column: state.fields.article || null,
    quantity_column: state.fields.quantity || null } }), {
    'dataset-updated': result => {
      if (state.sourceType !== 'dataset' || state.preview?.dataset_id !== result.dataset_id) return
      Object.assign(state.preview, result)
      state.analysis = null
      if (state.analysisRequest?.dataset_id === result.dataset_id) void executeAnalysis(container, state.analysisRequest)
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

export function disposeLive() {
  unbindAgent()
  const previous = state
  clearRefresh()
  previous.catalogController?.abort()
  state = emptyState()
  void deleteDataset(previous.preview?.dataset_id, previous.accessToken)
}
