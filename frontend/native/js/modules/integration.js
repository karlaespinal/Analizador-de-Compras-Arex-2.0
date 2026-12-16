import { bindAgent, unbindAgent } from '../services/agent.js'
import { getActiveCompanyId } from '../services/active-company.js'
import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { setActiveDataset } from '../services/active-dataset.js'
import { downloadFile, requestApi } from '../services/api-client.js'

const MAX_FILES = 10
const MAX_TOTAL_BYTES = 50 * 1024 * 1024
const PAGE_SIZE = 100

function emptyState() {
  return {
    accessToken: '', files: [], session: null, principalId: '', configs: {}, settings: {},
    method: 'left', normalize: false, analysis: null, result: null, action: '', error: '', notice: '',
  }
}

let state = emptyState()

function sourceDefaults(sources, principalId) {
  const principal = sources.find((source) => source.source_id === principalId)
  if (!principal) return {}
  return Object.fromEntries(sources.filter((source) => source.source_id !== principalId).map((source) => {
    const shared = source.columns.find((column) => principal.columns.includes(column))
    const principalColumn = shared ?? principal.columns[0] ?? ''
    const sourceColumn = shared ?? source.columns[0] ?? ''
    const columns = source.columns.filter((column) => column !== sourceColumn)
    return [source.source_id, {
      source_id: source.source_id,
      connectors: [{ principal_column: principalColumn, source_column: sourceColumn }],
      columns: columns.length ? columns : source.columns.slice(0, 1),
      duplicate_policy: 'all',
    }]
  }))
}

function clearResults() {
  state.analysis = null
  state.result = null
  state.notice = ''
}

function setSourceConfig(sourceId, config) {
  state.configs = { ...state.configs, [sourceId]: config }
  clearResults()
}

function deleteSession(sessionId, token) {
  if (!sessionId || !token) return Promise.resolve()
  return requestApi(`/api/v1/integrations/sessions/${encodeURIComponent(sessionId)}`, { method: 'DELETE', token }).catch(() => undefined)
}

function buildOperation(current = state) {
  if (!current.session || !current.principalId) throw new Error('Selecciona el archivo principal.')
  const sources = current.session.sources.filter((source) => source.source_id !== current.principalId).map((source) => {
    const config = current.configs[source.source_id]
    if (!config?.connectors.length || !config.columns.length) throw new Error(`Define conectores y al menos una columna para ${source.filename}.`)
    const principalColumns = config.connectors.map((connector) => connector.principal_column)
    const sourceColumns = config.connectors.map((connector) => connector.source_column)
    if (new Set(principalColumns).size !== principalColumns.length || new Set(sourceColumns).size !== sourceColumns.length) {
      throw new Error(`Cada conector de ${source.filename} debe usar columnas distintas.`)
    }
    if (new Set(config.columns).size !== config.columns.length) throw new Error(`No repitas columnas de salida para ${source.filename}.`)
    return config
  })
  return { principal_source_id: current.principalId, method: current.method, normalize: current.normalize, sources }
}

async function perform(container, action, callback) {
  const current = state
  if (!current.session || current.action) return
  current.error = ''
  current.action = action
  render(container)
  try {
    await callback(current)
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo completar la operación de integración.'
  } finally {
    if (state === current) {
      current.action = ''
      render(container)
    }
  }
}

async function prepareFiles(container, event) {
  event.preventDefault()
  state.error = ''
  state.notice = ''
  if (state.files.length < 2) {
    state.error = 'Selecciona al menos dos archivos CSV o Excel.'
    render(container)
    return
  }
  if (state.files.length > MAX_FILES) {
    state.error = `Puedes seleccionar hasta ${MAX_FILES} archivos por integración.`
    render(container)
    return
  }
  if (state.files.reduce((sum, file) => sum + file.size, 0) > MAX_TOTAL_BYTES) {
    state.error = 'El tamaño combinado supera el límite de 50 MB.'
    render(container)
    return
  }
  const files = state.files
  const previous = state
  state.action = 'upload'
  render(container)
  try {
    const body = new FormData()
    if (getActiveCompanyId()) body.append('company_id', getActiveCompanyId())
    files.forEach((file) => body.append('files', file, file.name))
    const created = await requestApi('/api/v1/integrations/sessions', { method: 'POST', token: previous.accessToken, body })
    if (state !== previous) {
      await deleteSession(created.integration_id, previous.accessToken)
      return
    }
    state.session = created
    state.principalId = created.sources[0]?.source_id ?? ''
    state.configs = sourceDefaults(created.sources, state.principalId)
    state.settings = Object.fromEntries(created.sources.map((source) => [source.source_id, {
      sheet: source.sheet ?? '',
      header_row: String(source.header_row),
    }]))
    state.notice = `Se prepararon ${created.sources.length} archivos temporales. Revisa las hojas y conectores antes de integrar.`
  } catch (error) {
    if (state === previous) state.error = error instanceof Error ? error.message : 'No se pudieron leer los archivos seleccionados.'
  } finally {
    if (state === previous) {
      state.action = ''
      render(container)
    }
  }
}

async function clearWorkspace(container) {
  const previous = state
  const sessionId = previous.session?.integration_id
  const token = previous.accessToken
  state = emptyState()
  state.accessToken = token
  render(container)
  await deleteSession(sessionId, token)
}

async function readSource(container, source) {
  const settings = state.settings[source.source_id] ?? { sheet: source.sheet ?? '', header_row: String(source.header_row) }
  const headerRow = Number.parseInt(settings.header_row, 10)
  if (!Number.isInteger(headerRow) || headerRow < 1 || headerRow > 50) {
    state.error = 'La fila de encabezado debe ser un número entre 1 y 50.'
    render(container)
    return
  }
  await perform(container, 'read', async (current) => {
    const updated = await requestApi(`/api/v1/integrations/sessions/${encodeURIComponent(current.session.integration_id)}/sources/${encodeURIComponent(source.source_id)}`, {
      method: 'PATCH',
      token: current.accessToken,
      body: { sheet: settings.sheet || null, header_row: headerRow },
    })
    if (state !== current) return
    current.session.sources = current.session.sources.map((item) => item.source_id === updated.source_id ? updated : item)
    current.settings = { ...current.settings, [source.source_id]: { sheet: updated.sheet ?? '', header_row: String(updated.header_row) } }
    current.configs = sourceDefaults(current.session.sources, current.principalId)
    clearResults()
    current.notice = `${source.filename} se volvió a leer con la hoja y encabezado seleccionados.`
  })
}

async function diagnose(container) {
  await perform(container, 'diagnose', async (current) => {
    const request = buildOperation(current)
    const result = await requestApi(`/api/v1/integrations/sessions/${encodeURIComponent(current.session.integration_id)}/diagnose`, {
      method: 'POST', token: current.accessToken, body: request,
    })
    if (state !== current) return
    current.analysis = result
    current.result = null
    current.notice = 'Diagnóstico calculado con las claves seleccionadas; aún no se ha generado el archivo consolidado.'
  })
}

async function execute(container) {
  await perform(container, 'execute', async (current) => {
    const request = buildOperation(current)
    const result = await requestApi(`/api/v1/integrations/sessions/${encodeURIComponent(current.session.integration_id)}/execute`, {
      method: 'POST', token: current.accessToken, body: request,
    })
    if (state !== current) return
    current.result = result
    current.analysis = null
    current.notice = `Integración calculada: ${result.rows.toLocaleString('es')} filas y ${result.columns.length} columnas. Publicando el resultado para el Centro de análisis…`
    const published = await requestApi(`/api/v1/integrations/sessions/${encodeURIComponent(current.session.integration_id)}/publish`, {
      method: 'POST', token: current.accessToken,
    })
    if (state !== current) {
      await requestApi(`/api/v1/data/${encodeURIComponent(published.dataset_id)}`, { method: 'DELETE', token: current.accessToken }).catch(() => undefined)
      return
    }
    setActiveDataset({ ...published, company_id: getActiveCompanyId(), source_kind: 'integration' })
    current.notice = `Integración publicada como fuente activa: ${published.rows.toLocaleString('es')} filas. Dashboard ya puede analizarla; los archivos originales no se modificaron.`
  })
}

async function loadResultPage(container, page) {
  const query = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) })
  await perform(container, 'page', async (current) => {
    const result = await requestApi(`/api/v1/integrations/sessions/${encodeURIComponent(current.session.integration_id)}/result?${query}`, { token: current.accessToken })
    if (state === current) current.result = result
  })
}

async function exportResult(container, format) {
  await perform(container, 'export', async (current) => {
    await downloadFile(`/api/v1/integrations/sessions/${encodeURIComponent(current.session.integration_id)}/export?format=${format}`, {
      method: 'GET', token: current.accessToken, filename: `integracion_arex.${format}`,
    })
    if (state === current) current.notice = `Archivo ${format.toUpperCase()} exportado con todas las filas del resultado.`
  })
}

function changePrincipal(principalId) {
  state.principalId = principalId
  state.configs = sourceDefaults(state.session.sources, principalId)
  clearResults()
}

function renderUpload(container) {
  const card = element('section', 'data-native-card')
  const title = element('div', 'data-native-card-heading')
  title.append(element('span', 'data-native-icon', '⇄'), element('div'))
  title.lastChild.append(element('h2', '', 'Fuentes de integración'), element('p', '', 'Selecciona archivos tabulares para unirlos con Python.'))
  const form = document.createElement('form')
  const fileLabel = element('label', `integration-native-file${state.files.length ? ' integration-native-file--selected' : ''}`)
  const input = textInput({ name: 'files', type: 'file' })
  input.multiple = true
  input.accept = '.csv,.xls,.xlsx,.xlsm'
  input.className = 'data-native-file-input'
  input.disabled = Boolean(state.action)
  input.addEventListener('change', () => {
    state.files = Array.from(input.files ?? [])
    state.error = ''
    state.notice = ''
    render(container)
  })
  const names = state.files.map((file) => file.name).join(' · ')
  fileLabel.append(element('span', 'data-native-file-mark', '▤'))
  const copy = element('span', 'data-native-file-copy')
  copy.append(element('strong', '', state.files.length ? `${state.files.length} archivos seleccionados` : 'Seleccionar archivos CSV o Excel'), element('small', '', names || 'Hasta 10 archivos y 50 MB en conjunto.'))
  fileLabel.append(copy, element('span', 'data-native-file-action', 'Examinar'), input)
  form.append(fileLabel, button(state.action === 'upload' ? 'Leyendo fuentes…' : 'Preparar archivos', 'data-native-button', null, { type: 'submit', disabled: Boolean(state.action) || state.files.length < 2 }))
  form.addEventListener('submit', (event) => { void prepareFiles(container, event) })
  card.append(title, form, element('p', 'data-native-privacy', '✓  Los archivos se aíslan por usuario, vencen a los 15 minutos y no modifican los originales.'))
  container.append(card)
}

function renderSourceCard(container, source) {
  const card = element('details', 'data-native-card integration-native-source')
  const summary = element('summary', 'integration-native-source-summary')
  summary.append(element('strong', '', source.filename), element('span', '', `${source.rows.toLocaleString('es')} filas · ${source.columns.length} columnas`))
  card.append(summary)
  const settings = state.settings[source.source_id] ?? { sheet: source.sheet ?? '', header_row: String(source.header_row) }
  const controls = element('div', 'integration-native-settings')
  if (source.sheets.length) {
    const sheet = selectInput('sheet', source.sheets, settings.sheet)
    sheet.addEventListener('change', () => { state.settings[source.source_id] = { ...settings, sheet: sheet.value } })
    controls.append(field('Hoja Excel', sheet, 'native-field'))
  }
  const header = textInput({ name: 'header-row', value: settings.header_row, type: 'number', min: 1, max: 50, required: true })
  header.addEventListener('input', () => { state.settings[source.source_id] = { ...settings, header_row: header.value } })
  controls.append(field('Fila de encabezado', header, 'native-field'))
  controls.append(button(state.action === 'read' ? 'Aplicando lectura…' : 'Aplicar lectura', 'data-native-button data-native-button--outline', () => { void readSource(container, source) }, { disabled: Boolean(state.action) }))
  card.append(controls)
  card.append(dataTable(source.columns, source.preview.slice(0, 5), { className: 'native-data-table integration-native-preview', emptyText: 'La fuente aún no contiene filas.' }))
  return card
}

function renderSourceConfig(source, principal, container) {
  const config = state.configs[source.source_id]
  if (!config) return null
  const article = element('article', 'integration-native-source-config')
  const head = element('div', 'integration-native-config-head')
  head.append(element('div', '', ''), element('span', 'integration-native-badge', 'Fuente secundaria'))
  head.firstChild.append(element('h3', '', source.filename), element('p', '', `Conectores para ${principal.filename}`))
  article.append(head)
  const connectors = element('div', 'integration-native-connectors')
  config.connectors.forEach((connector, index) => {
    const row = element('div', 'integration-native-connector')
    const principalSelect = selectInput(`principal-${index}`, principal.columns, connector.principal_column)
    principalSelect.addEventListener('change', () => {
      const current = state.configs[source.source_id]
      setSourceConfig(source.source_id, { ...current, connectors: current.connectors.map((item, currentIndex) => currentIndex === index ? { ...item, principal_column: principalSelect.value } : item) })
      render(container)
    })
    const sourceSelect = selectInput(`source-${index}`, source.columns, connector.source_column)
    sourceSelect.addEventListener('change', () => {
      const current = state.configs[source.source_id]
      setSourceConfig(source.source_id, { ...current, connectors: current.connectors.map((item, currentIndex) => currentIndex === index ? { ...item, source_column: sourceSelect.value } : item) })
      render(container)
    })
    row.append(field(`Campo principal · ${index + 1}`, principalSelect, 'native-field'), element('span', 'integration-native-link', '↔'), field(`Campo de ${source.filename}`, sourceSelect, 'native-field'))
    row.append(button('×', 'integration-native-remove', () => {
      const current = state.configs[source.source_id]
      if (current.connectors.length > 1) setSourceConfig(source.source_id, { ...current, connectors: current.connectors.filter((_, currentIndex) => currentIndex !== index) })
      render(container)
    }, { disabled: config.connectors.length <= 1, ariaLabel: 'Quitar conector' }))
    connectors.append(row)
  })
  const addConnector = button('+ Agregar conector compuesto', 'data-native-button data-native-button--outline', () => {
    const current = state.configs[source.source_id]
    if (current.connectors.length >= 20) return
    const principalColumn = principal.columns.find((column) => !current.connectors.some((item) => item.principal_column === column))
    const sourceColumn = source.columns.find((column) => !current.connectors.some((item) => item.source_column === column))
    if (!principalColumn || !sourceColumn) {
      state.error = 'No hay más columnas distintas disponibles para agregar un conector compuesto.'
    } else {
      setSourceConfig(source.source_id, { ...current, connectors: [...current.connectors, { principal_column: principalColumn, source_column: sourceColumn }] })
    }
    render(container)
  }, { disabled: config.connectors.length >= 20 })
  connectors.append(addConnector)
  article.append(connectors)

  const output = element('fieldset', 'integration-native-output')
  output.append(element('legend', '', 'Columnas que se incorporarán'))
  const columnList = element('div', 'integration-native-column-list')
  for (const column of source.columns) {
    const label = element('label', 'integration-native-column-option')
    const checkbox = document.createElement('input')
    checkbox.type = 'checkbox'
    checkbox.checked = config.columns.includes(column)
    checkbox.addEventListener('change', () => {
      const current = state.configs[source.source_id]
      const columns = checkbox.checked ? [...current.columns, column] : current.columns.filter((item) => item !== column)
      setSourceConfig(source.source_id, { ...current, columns })
      render(container)
    })
    label.append(checkbox, element('span', '', column))
    columnList.append(label)
  }
  output.append(columnList, element('small', '', 'Los conectores se usan para la unión; selecciónalos también si quieres conservarlos en el resultado.'))
  const duplicatePolicy = selectInput('duplicate-policy', [
    { value: 'all', label: 'Combinar todas las coincidencias' },
    { value: 'first', label: 'Tomar el primer registro' },
    { value: 'last', label: 'Tomar el último registro' },
  ], config.duplicate_policy)
  duplicatePolicy.addEventListener('change', () => setSourceConfig(source.source_id, { ...state.configs[source.source_id], duplicate_policy: duplicatePolicy.value }))
  article.append(output, field('Registros duplicados', duplicatePolicy, 'native-field'))
  return article
}

function renderAnalysis(container) {
  if (!state.analysis) return
  const card = element('section', 'data-native-card')
  card.append(element('span', 'data-native-kicker', 'DIAGNÓSTICO DE CONECTORES'), element('h2', '', 'Coincidencias calculadas'))
  card.append(element('p', 'integration-native-note', 'Conteos calculados sobre los datos cargados; las filas estimadas para varias uniones son orientativas.'))
  const list = element('div', 'integration-native-diagnostics')
  for (const item of state.analysis.diagnostics) {
    const diagnostic = element('article', 'integration-native-diagnostic')
    diagnostic.append(element('h3', '', item.archivo), element('strong', '', `${(item.porcentaje_coincidencia * 100).toLocaleString('es', { maximumFractionDigits: 1 })}% de coincidencia`))
    const values = [
      ['Coinciden en principal', item.coincidencias_principal],
      ['Sin coincidencia', item.sin_coincidencia_principal],
      ['Grupos duplicados', item.grupos_duplicados],
      ['Celdas conectoras vacías', item.celdas_conector_vacias],
      ['Filas estimadas', item.filas_estimadas],
    ]
    const listItems = document.createElement('dl')
    for (const [label, value] of values) {
      const row = document.createElement('div')
      row.append(element('dt', '', label), element('dd', '', Number(value).toLocaleString('es')))
      listItems.append(row)
    }
    diagnostic.append(listItems)
    if (item.tipos_incompatibles?.length) diagnostic.append(feedback('info', 'Hay tipos distintos entre algunos conectores. Considera activar la normalización.'))
    list.append(diagnostic)
  }
  card.append(list)
  container.append(card)
}

function renderResult(container) {
  const result = state.result
  if (!result) return
  const card = element('section', 'data-native-card integration-native-result')
  const header = element('div', 'data-native-preview-heading')
  header.append(element('div'), element('div', 'data-native-stats'))
  header.firstChild.append(element('span', 'data-native-kicker', 'VISTA PREVIA CONSOLIDADA'), element('h2', '', 'Resultado de la integración'), element('p', '', 'La vista muestra hasta 100 filas; las descargas incluyen el resultado completo.'))
  header.lastChild.append(element('span', '', `${result.rows.toLocaleString('es')} filas`), element('span', '', `${result.columns.length} columnas`), element('span', '', result.method.toUpperCase()))
  card.append(header, dataTable(result.columns, result.records, { emptyText: 'La integración no devolvió filas.' }))
  const footer = element('div', 'data-native-pagination')
  footer.append(element('span', '', `Página ${result.page} de ${result.total_pages.toLocaleString('es')}`))
  const pages = element('div', 'data-native-pagination-controls')
  pages.append(button('‹', 'data-native-page-button', () => { void loadResultPage(container, result.page - 1) }, { disabled: Boolean(state.action) || result.page <= 1, ariaLabel: 'Página anterior' }))
  pages.append(button('›', 'data-native-page-button', () => { void loadResultPage(container, result.page + 1) }, { disabled: Boolean(state.action) || result.page >= result.total_pages, ariaLabel: 'Página siguiente' }))
  const exports = element('div', 'integration-native-exports')
  exports.append(button('CSV', 'data-native-button data-native-button--outline', () => { void exportResult(container, 'csv') }, { disabled: Boolean(state.action) }))
  exports.append(button('Excel', 'data-native-button data-native-button--outline', () => { void exportResult(container, 'xlsx') }, { disabled: Boolean(state.action) }))
  footer.append(pages, exports)
  card.append(footer)
  container.append(card)
}

function renderWorkspace(container) {
  const workspace = state.session
  const filesCard = element('section', 'data-native-card')
  const title = element('div', 'data-native-preview-heading')
  title.append(element('div'))
  title.firstChild.append(element('span', 'data-native-kicker', 'FUENTES DE INTEGRACIÓN'), element('h2', '', 'Archivos y lectura'), element('p', '', 'Revisa la hoja, la fila de encabezado y una pequeña muestra de cada fuente.'))
  title.append(button('Nueva integración', 'data-native-button data-native-button--subtle', () => { void clearWorkspace(container) }, { disabled: Boolean(state.action) }))
  filesCard.append(title)
  const sources = element('div', 'integration-native-sources')
  for (const source of workspace.sources) sources.append(renderSourceCard(container, source))
  filesCard.append(sources)
  container.append(filesCard)

  const principal = workspace.sources.find((source) => source.source_id === state.principalId)
  if (!principal) return
  const configCard = element('section', 'data-native-card')
  configCard.append(element('span', 'data-native-kicker', 'UNIONES ENTRE FUENTES'), element('h2', '', 'Configurar integración'))
  configCard.append(element('p', 'integration-native-note', 'Las claves vacías no se consideran coincidencias; normalizar compara texto sin espacios externos ni diferencias de mayúsculas.'))
  const global = element('div', 'integration-native-global')
  const principalSelect = selectInput('principal-file', workspace.sources.map((source) => ({ value: source.source_id, label: source.filename })), state.principalId)
  principalSelect.addEventListener('change', () => {
    changePrincipal(principalSelect.value)
    render(container)
  })
  global.append(field('Archivo principal', principalSelect, 'native-field'))
  const method = selectInput('method', [
    { value: 'left', label: 'LEFT · conservar el principal' },
    { value: 'inner', label: 'INNER · solo coincidencias' },
    { value: 'outer', label: 'FULL OUTER · conservar todos' },
  ], state.method)
  method.addEventListener('change', () => { state.method = method.value; clearResults(); render(container) })
  global.append(field('Método de integración', method, 'native-field'))
  const normalizeLabel = element('label', 'integration-native-toggle')
  const normalize = document.createElement('input')
  normalize.type = 'checkbox'
  normalize.checked = state.normalize
  normalize.addEventListener('change', () => { state.normalize = normalize.checked; clearResults(); render(container) })
  normalizeLabel.append(normalize, element('span', '', 'Normalizar conectores'))
  global.append(normalizeLabel)
  configCard.append(global)

  const sourcesList = element('div', 'integration-native-config-list')
  for (const source of workspace.sources.filter((item) => item.source_id !== principal.source_id)) {
    const config = renderSourceConfig(source, principal, container)
    if (config) sourcesList.append(config)
  }
  configCard.append(sourcesList)
  const actions = element('div', 'integration-native-actions')
  actions.append(button(state.action === 'diagnose' ? 'Calculando…' : 'Diagnosticar coincidencias', 'data-native-button data-native-button--outline', () => { void diagnose(container) }, { disabled: Boolean(state.action) }))
  actions.append(button(state.action === 'execute' ? 'Integrando…' : 'Ejecutar integración', 'data-native-button', () => { void execute(container) }, { disabled: Boolean(state.action) || workspace.sources.length < 2 }))
  configCard.append(actions)
  container.append(configCard)
  renderAnalysis(container)
  renderResult(container)
}

function render(container) {
  container.replaceChildren()
  const header = element('header', 'data-native-heading')
  header.append(element('p', 'data-native-eyebrow', 'AREX 2.0 · PREPARACIÓN DE DATOS'), element('h1', '', 'Integración de datos'), element('p', '', 'Une archivos tabulares por conectores, revisa coincidencias y descarga un resultado calculado en Python.'))
  container.append(header)
  if (state.error) container.append(feedback('error', state.error))
  if (state.notice) container.append(feedback('success', state.notice))
  if (state.session) renderWorkspace(container)
  else renderUpload(container)
}

export function renderIntegration(container, accessToken) {
  bindAgent('integracion-datos', () => ({ integration_id: state.session?.integration_id }), {
    'integration-updated': result => {
      if (result.integration_id === state.session?.integration_id) {
        state.result = result.result
        render(container)
      }
    }
  })
  state.accessToken = accessToken
  render(container)
}

export function disposeIntegration() {
  unbindAgent()
  const previous = state
  state = emptyState()
  void deleteSession(previous.session?.integration_id, previous.accessToken)
}