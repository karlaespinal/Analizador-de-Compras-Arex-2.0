import { bindAgent, unbindAgent } from '../services/agent.js'
import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { requestApi } from '../services/api-client.js'

const PAGE_SIZE = 25
const DEFAULT_BROWSE_COLUMNS = 50
const MAX_BROWSE_COLUMNS = 100
const AGGREGATIONS = ['Suma', 'Promedio', 'Mínimo', 'Máximo', 'Conteo']
const TEXT_AGGREGATIONS = ['Mínimo', 'Máximo', 'Conteo']

function emptyState() {
  return {
    accessToken: '', initialized: false, connections: [], connectionId: '', catalog: null, schema: '',
    view: 'relations', busy: false, loadingConnections: false, error: '', notice: '',
    table: '', search: '', page: 1, tableRows: null, selectedBrowseColumns: [], rowsBusy: false,
    selectedRow: null, relatedRows: null, rowTimer: undefined, rowController: undefined,
    baseColumns: [], manualSource: '', manualTarget: '', sourceColumns: [], targetColumns: [],
    keyPairSource: '', keyPairTarget: '', keyPairs: [], cardinality: 'N:1', relationName: '',
    suggestions: [], selectedBaseColumns: [], joinConfigs: [], joinPreview: null,
  }
}

let state = emptyState()

function pathForConnection(connectionId, suffix = '') {
  return `/api/v1/related-tables/connections/${encodeURIComponent(connectionId)}${suffix}`
}

function schemaQuery(schema) {
  return schema ? `?schema=${encodeURIComponent(schema)}` : ''
}

function clearFeedback() {
  state.error = ''
  state.notice = ''
}

function relationLinks(table = state.table) {
  if (!state.catalog || !table) return []
  const links = []
  for (const relation of state.catalog.relations) {
    if (relation.tab_o === table && relation.esq_o === state.catalog.schema) {
      links.push({
        relation,
        targetTable: relation.tab_d,
        targetSchema: relation.esq_d ?? '',
        baseColumns: relation.cols_o,
        targetColumns: relation.cols_d,
        oneToMany: relation.card === 'N:N',
      })
    }
    if (relation.tab_d === table && relation.esq_d === state.catalog.schema) {
      links.push({
        relation,
        targetTable: relation.tab_o,
        targetSchema: relation.esq_o ?? '',
        baseColumns: relation.cols_d,
        targetColumns: relation.cols_o,
        oneToMany: relation.card === 'N:1' || relation.card === 'N:N',
      })
    }
  }
  return links
}

function columnsForRelation(relation) {
  return `${relation.tab_o}.${relation.cols_o.join(', ')} → ${relation.tab_d}.${relation.cols_d.join(', ')}`
}

async function loadColumns(current) {
  if (!current.connectionId || !current.table) return
  const schema = schemaQuery(current.schema)
  const basePath = pathForConnection(current.connectionId, `/tables/${encodeURIComponent(current.table)}/columns${schema}`)
  const sourceTable = current.manualSource || current.table
  const targetTable = current.manualTarget || current.catalog?.tables.find((item) => item.name !== sourceTable)?.name || ''
  const sourcePath = pathForConnection(current.connectionId, `/tables/${encodeURIComponent(sourceTable)}/columns${schemaQuery(current.schema)}`)
  const targetPath = targetTable ? pathForConnection(current.connectionId, `/tables/${encodeURIComponent(targetTable)}/columns${schemaQuery(current.schema)}`) : null
  const [base, source, target] = await Promise.all([
    requestApi(basePath, { token: current.accessToken }),
    requestApi(sourcePath, { token: current.accessToken }),
    targetPath ? requestApi(targetPath, { token: current.accessToken }) : Promise.resolve({ columns: [] }),
  ])
  if (state !== current) return
  current.baseColumns = base.columns ?? []
  current.selectedBrowseColumns = current.baseColumns.slice(0, DEFAULT_BROWSE_COLUMNS).map((item) => item.Columna)
  current.selectedBaseColumns = current.baseColumns.map((item) => item.Columna)
  current.sourceColumns = source.columns ?? []
  current.targetColumns = target.columns ?? []
  current.selectedRow = null
  current.relatedRows = null
  current.joinConfigs = []
  current.joinPreview = null
}

async function loadCatalog(container, { refresh = false } = {}) {
  const current = state
  if (!current.connectionId || current.busy) return
  current.error = ''
  current.busy = true
  current.catalog = null
  render(container)
  try {
    const suffix = refresh ? `/catalog/refresh${schemaQuery(current.schema)}` : `/catalog${schemaQuery(current.schema)}`
    const result = await requestApi(pathForConnection(current.connectionId, suffix), {
      method: refresh ? 'POST' : 'GET', token: current.accessToken,
    })
    if (state !== current) return
    current.catalog = result
    const tableNames = result.tables.map((item) => item.name)
    current.table = tableNames.includes(current.table) ? current.table : tableNames[0] ?? ''
    current.manualSource = tableNames.includes(current.manualSource) ? current.manualSource : tableNames[0] ?? ''
    current.manualTarget = tableNames.includes(current.manualTarget) && current.manualTarget !== current.manualSource
      ? current.manualTarget
      : tableNames.find((name) => name !== current.manualSource) ?? ''
    if (current.table) await loadColumns(current)
    if (state === current) current.notice = refresh ? 'Catálogo y metadatos actualizados.' : ''
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo leer el catálogo.'
  } finally {
    if (state === current) {
      current.busy = false
      render(container)
      if (current.view === 'browse' && current.table && current.selectedBrowseColumns.length) startRowsQuery(container, 1)
    }
  }
}

async function loadConnections(container) {
  const current = state
  current.loadingConnections = true
  render(container)
  try {
    const connections = await requestApi('/api/v1/related-tables/connections', { token: current.accessToken })
    if (state !== current) return
    current.connections = connections
    if (!current.connectionId || !connections.some((item) => item.connection_id === current.connectionId)) {
      current.connectionId = connections[0]?.connection_id ?? ''
    }
    if (current.connectionId) await loadCatalog(container)
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudieron leer las conexiones.'
  } finally {
    if (state === current) {
      current.loadingConnections = false
      render(container)
    }
  }
}

async function runAction(container, callback) {
  const current = state
  if (current.busy) return
  current.error = ''
  current.busy = true
  render(container)
  try {
    await callback(current)
  } catch (error) {
    if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo completar la solicitud.'
  } finally {
    if (state === current) {
      current.busy = false
      render(container)
    }
  }
}

async function loadManualColumns(container) {
  const current = state
  if (!current.connectionId || !current.manualSource || !current.manualTarget) return
  try {
    const schema = schemaQuery(current.schema)
    const [source, target] = await Promise.all([
      requestApi(pathForConnection(current.connectionId, `/tables/${encodeURIComponent(current.manualSource)}/columns${schema}`), { token: current.accessToken }),
      requestApi(pathForConnection(current.connectionId, `/tables/${encodeURIComponent(current.manualTarget)}/columns${schema}`), { token: current.accessToken }),
    ])
    if (state !== current) return
    current.sourceColumns = source.columns ?? []
    current.targetColumns = target.columns ?? []
    render(container)
  } catch (error) {
    if (state === current) {
      current.error = error instanceof Error ? error.message : 'No se pudieron leer las columnas de la relación.'
      render(container)
    }
  }
}

function startRowsQuery(container, page = state.page, { preserveSearchFocus = false } = {}) {
  const current = state
  if (!current.connectionId || !current.table || current.view !== 'browse' || !current.selectedBrowseColumns.length) return
  const search = preserveSearchFocus ? container.querySelector('[name="related-search"]') : null
  const cursor = search?.selectionStart ?? null
  current.rowController?.abort()
  window.clearTimeout(current.rowTimer)
  current.page = page
  current.tableRows = null
  current.rowsBusy = true
  current.error = ''
  const controller = new AbortController()
  current.rowController = controller
  render(container)
  if (search) {
    const updated = container.querySelector('[name="related-search"]')
    updated?.focus()
    if (cursor !== null) {
      try { updated?.setSelectionRange(cursor, cursor) } catch { /* Input search puede no exponer selección. */ }
    }
  }
  current.rowTimer = window.setTimeout(async () => {
    try {
      const result = await requestApi(pathForConnection(current.connectionId, '/tables/rows'), {
        method: 'POST',
        token: current.accessToken,
        signal: controller.signal,
        body: {
          schema: current.schema || null,
          table: current.table,
          search: current.search,
          page: current.page,
          page_size: PAGE_SIZE,
          columns: current.selectedBrowseColumns,
        },
      })
      if (state !== current || controller.signal.aborted) return
      current.tableRows = result
      current.error = ''
    } catch (error) {
      if (state === current && !controller.signal.aborted) current.error = error instanceof Error ? error.message : 'No se pudieron consultar las filas.'
    } finally {
      if (state === current && !controller.signal.aborted) {
        current.rowsBusy = false
        render(container)
      }
    }
  }, current.search ? 250 : 0)
}

async function selectTable(container, table) {
  const current = state
  current.table = table
  current.search = ''
  current.page = 1
  current.selectedRow = null
  current.relatedRows = null
  current.tableRows = null
  current.joinConfigs = []
  current.joinPreview = null
  current.busy = true
  render(container)
  try {
    await loadColumns(current)
    if (state === current) render(container)
    if (state === current && current.view === 'browse') startRowsQuery(container, 1)
  } catch (error) {
    if (state === current) {
      current.error = error instanceof Error ? error.message : 'No se pudieron leer las columnas de la tabla.'
      current.baseColumns = []
    }
  } finally {
    if (state === current) {
      current.busy = false
      render(container)
    }
  }
}

async function createRelation(container, event) {
  event.preventDefault()
  const current = state
  if (!current.connectionId || !current.keyPairs.length) {
    current.error = 'Añade al menos un par de columnas llave para crear la relación.'
    render(container)
    return
  }
  await runAction(container, async (active) => {
    await requestApi(pathForConnection(active.connectionId, '/manual-relations'), {
      method: 'POST', token: active.accessToken,
      body: {
        schema: active.schema || null,
        source_table: active.manualSource,
        source_columns: active.keyPairs.map((pair) => pair.source),
        target_table: active.manualTarget,
        target_columns: active.keyPairs.map((pair) => pair.target),
        cardinality: active.cardinality,
        name: active.relationName,
      },
    })
    active.keyPairs = []
    active.keyPairSource = ''
    active.keyPairTarget = ''
    active.relationName = ''
    active.notice = 'Relación manual creada para esta conexión temporal.'
    active.catalog = await requestApi(pathForConnection(active.connectionId, `/catalog${schemaQuery(active.schema)}`), { token: active.accessToken })
  })
}

async function loadSuggestions(container) {
  const current = state
  await runAction(container, async (active) => {
    active.suggestions = await requestApi(pathForConnection(active.connectionId, `/suggestions${schemaQuery(active.schema)}`), {
      method: 'POST', token: active.accessToken,
    })
    if (!active.suggestions.length) active.notice = 'No se encontraron sugerencias nuevas basadas en nombres de llaves primarias.'
  })
}

async function saveSuggestion(container, suggestion) {
  await runAction(container, async (current) => {
    await requestApi(pathForConnection(current.connectionId, '/manual-relations'), {
      method: 'POST', token: current.accessToken,
      body: {
        schema: current.schema || null,
        source_table: suggestion.tab_o,
        source_columns: suggestion.cols_o,
        target_table: suggestion.tab_d,
        target_columns: suggestion.cols_d,
        cardinality: suggestion.card,
        name: suggestion.nombre,
      },
    })
    current.suggestions = current.suggestions.filter((item) => item.id !== suggestion.id)
    current.notice = 'Sugerencia aceptada como relación manual temporal.'
    current.catalog = await requestApi(pathForConnection(current.connectionId, `/catalog${schemaQuery(current.schema)}`), { token: current.accessToken })
  })
}

async function deleteRelation(container, relation) {
  await runAction(container, async (current) => {
    await requestApi(pathForConnection(current.connectionId, `/manual-relations/${encodeURIComponent(relation.id)}${schemaQuery(current.schema)}`), {
      method: 'DELETE', token: current.accessToken,
    })
    current.catalog = await requestApi(pathForConnection(current.connectionId, `/catalog${schemaQuery(current.schema)}`), { token: current.accessToken })
    current.notice = 'Relación manual eliminada.'
  })
}

async function openRelated(container, link) {
  const current = state
  if (!current.selectedRow) return
  const filters = Object.fromEntries(link.baseColumns.map((column, index) => [link.targetColumns[index], current.selectedRow[column]]))
  if (Object.values(filters).some((value) => value === null || value === undefined)) {
    current.error = 'La fila seleccionada contiene una llave vacía y no se puede seguir la relación.'
    render(container)
    return
  }
  await runAction(container, async (active) => {
    active.relatedRows = await requestApi(pathForConnection(active.connectionId, '/navigate'), {
      method: 'POST', token: active.accessToken,
      body: { schema: link.targetSchema || null, table: link.targetTable, filters },
    })
  })
}

async function addJoin(container, relationId) {
  const current = state
  if (current.joinConfigs.some((item) => item.relationId === relationId) || current.joinConfigs.length >= 5) return
  const link = relationLinks().find((item) => item.relation.id === relationId)
  if (!link) return
  try {
    const result = await requestApi(pathForConnection(current.connectionId, `/tables/${encodeURIComponent(link.targetTable)}/columns${schemaQuery(link.targetSchema)}`), { token: current.accessToken })
    if (state !== current) return
    current.joinConfigs.push({
      relationId, targetTable: link.targetTable, targetSchema: link.targetSchema,
      columns: result.columns ?? [], selectedColumns: [], joinType: 'left', aggregations: {},
    })
    current.joinPreview = null
    render(container)
  } catch (error) {
    if (state === current) {
      current.error = error instanceof Error ? error.message : 'No se pudieron leer las columnas relacionadas.'
      render(container)
    }
  }
}

async function previewJoin(container) {
  const current = state
  if (!current.selectedBaseColumns.length || !current.joinConfigs.length || current.joinConfigs.some((item) => !item.selectedColumns.length)) {
    current.error = 'Elige columnas de la tabla base y de cada tabla relacionada.'
    render(container)
    return
  }
  await runAction(container, async (active) => {
    active.joinPreview = await requestApi(pathForConnection(active.connectionId, '/join-preview'), {
      method: 'POST', token: active.accessToken,
      body: {
        schema: active.schema || null,
        table: active.table,
        columns: active.selectedBaseColumns,
        joins: active.joinConfigs.map((item) => ({
          relation_id: item.relationId,
          join_type: item.joinType,
          columns: item.selectedColumns,
          aggregations: item.aggregations,
        })),
      },
    })
  })
}

function renderConnectionControls(container) {
  const card = element('section', 'data-native-card related-native-connection-context')
  const heading = element('div', 'data-native-card-heading')
  heading.append(element('span', 'data-native-icon', '⌘'), element('div'))
  heading.lastChild.append(element('h2', '', 'Conexión para explorar'), element('p', '', 'Administra las conexiones desde Configuraciones.'))
  card.append(heading)
  if (state.connections.length) {
    const active = element('div', 'related-native-active')
    const connection = selectInput('connection', state.connections.map((item) => ({ value: item.connection_id, label: item.label })), state.connectionId)
    connection.addEventListener('change', () => {
      state.connectionId = connection.value
      state.schema = ''
      state.catalog = null
      clearFeedback()
      render(container)
      void loadCatalog(container)
    })
    active.append(field('Conexión activa', connection, 'native-field'))
    if (state.catalog?.schemas.length) {
      const schema = selectInput('schema', [{ value: '', label: '(Predeterminado)' }, ...state.catalog.schemas.map((name) => ({ value: name, label: name }))], state.schema)
      schema.addEventListener('change', () => {
        state.schema = schema.value
        state.page = 1
        state.search = ''
        void loadCatalog(container)
      })
      active.append(field('Esquema', schema, 'native-field'))
    }
    active.append(button('Actualizar catálogo', 'data-native-button data-native-button--outline', () => { void loadCatalog(container, { refresh: true }) }, { disabled: state.busy }))
    card.append(active)
  } else if (state.loadingConnections) {
    card.append(feedback('info', 'Buscando conexiones SQL temporales de esta sesión…'))
  } else {
    const empty = element('p', 'related-native-empty-copy', 'No hay conexiones activas. Crea una conexión en ')
    const link = element('a', '', 'Configuraciones')
    link.href = '#/configuraciones'
    empty.append(link, element('span', '', '.'))
    card.append(empty)
  }
  if (state.error) card.append(feedback('error', state.error))
  if (state.notice) card.append(feedback('success', state.notice))
  container.append(card)
}

function renderRelations(container) {
  const catalog = state.catalog
  const card = element('section', 'data-native-card')
  const header = element('div', 'data-native-preview-heading')
  header.append(element('div'))
  header.firstChild.append(element('span', 'data-native-kicker', 'CATÁLOGO RELACIONAL'), element('h2', '', 'Relaciones del esquema'))
  header.append(button('Buscar sugerencias', 'data-native-button data-native-button--outline', () => { void loadSuggestions(container) }, { disabled: state.busy }))
  card.append(header)
  if (catalog.foreign_key_error) card.append(feedback('info', `${catalog.foreign_key_error} Puedes definir relaciones manualmente.`))
  if (!catalog.relations.length) card.append(element('p', 'related-native-empty-copy', 'No hay llaves foráneas declaradas. Puedes crear una relación manual o analizar sugerencias.'))
  const relations = element('div', 'related-native-relations')
  for (const relation of catalog.relations) {
    const item = element('article', 'related-native-relation')
    const copy = element('div')
    copy.append(element('strong', '', relation.nombre || `${relation.tab_o} → ${relation.tab_d}`), element('span', '', columnsForRelation(relation)), element('small', '', `${relation.origen} · ${relation.card}`))
    item.append(copy)
    if (relation.origen === 'manual') item.append(button('Eliminar', 'data-native-button data-native-button--subtle', () => { void deleteRelation(container, relation) }, { disabled: state.busy }))
    relations.append(item)
  }
  card.append(relations)
  if (state.suggestions.length) {
    const suggestions = element('div', 'related-native-suggestions')
    suggestions.append(element('h3', '', 'Sugerencias por nombre de clave'), element('p', '', 'Propuestas por nombres de columnas y llaves primarias; revísalas antes de aceptar.'))
    for (const suggestion of state.suggestions) {
      const item = element('article', 'related-native-relation')
      item.append(element('div', '', `${suggestion.tab_o} → ${suggestion.tab_d} · ${columnsForRelation(suggestion)} · ${suggestion.card}`))
      item.append(button('Guardar', 'data-native-button', () => { void saveSuggestion(container, suggestion) }, { disabled: state.busy }))
      suggestions.append(item)
    }
    card.append(suggestions)
  }
  card.append(renderManualRelationForm(container))
  container.append(card)
}

function renderManualRelationForm(container) {
  const box = element('section', 'related-native-manual')
  box.append(element('h3', '', 'Crear relación manual'), element('p', '', 'Útil cuando la base no declara llaves foráneas. Las relaciones manuales duran mientras esta conexión temporal esté activa.'))
  const form = document.createElement('form')
  const names = state.catalog.tables.map((item) => item.name)
  const source = selectInput('source-table', names, state.manualSource)
  source.addEventListener('change', () => {
    state.manualSource = source.value
    if (state.manualTarget === source.value) state.manualTarget = names.find((item) => item !== source.value) ?? ''
    state.keyPairs = []
    state.keyPairSource = ''
    state.keyPairTarget = ''
    void loadManualColumns(container)
  })
  form.append(field('Tabla origen', source, 'native-field'))
  const sourceColumn = selectInput('source-column', state.sourceColumns.map((item) => ({ value: item.Columna, label: `${item.Columna} · ${item['Tipo de dato']}` })), state.keyPairSource, { placeholder: 'Seleccionar…' })
  sourceColumn.addEventListener('change', () => {
    state.keyPairSource = sourceColumn.value
    render(container)
  })
  form.append(field('Columna origen', sourceColumn, 'native-field'))
  const target = selectInput('target-table', names.filter((name) => name !== state.manualSource), state.manualTarget)
  target.addEventListener('change', () => {
    state.manualTarget = target.value
    state.keyPairs = []
    state.keyPairSource = ''
    state.keyPairTarget = ''
    void loadManualColumns(container)
  })
  form.append(field('Tabla destino', target, 'native-field'))
  const targetColumn = selectInput('target-column', state.targetColumns.map((item) => ({ value: item.Columna, label: `${item.Columna} · ${item['Tipo de dato']}` })), state.keyPairTarget, { placeholder: 'Seleccionar…' })
  targetColumn.addEventListener('change', () => {
    state.keyPairTarget = targetColumn.value
    render(container)
  })
  form.append(field('Columna destino', targetColumn, 'native-field'))
  const cardinality = selectInput('cardinality', [
    { value: 'N:1', label: 'N:1 · Muchos a uno' }, { value: '1:1', label: '1:1 · Uno a uno' }, { value: 'N:N', label: 'N:N · Muchos a muchos' },
  ], state.cardinality)
  cardinality.addEventListener('change', () => { state.cardinality = cardinality.value })
  form.append(field('Cardinalidad', cardinality, 'native-field'))
  const name = textInput({ name: 'relation-name', value: state.relationName, maxLength: 128, placeholder: 'Nombre opcional' })
  name.addEventListener('input', () => { state.relationName = name.value })
  form.append(field('Nombre opcional', name, 'native-field'))
  const actions = element('div', 'related-native-key-actions')
  actions.append(button('Añadir par de llaves', 'data-native-button data-native-button--outline', () => {
    if (!state.keyPairSource || !state.keyPairTarget || state.keyPairs.length >= 8) return
    state.keyPairs.push({ source: state.keyPairSource, target: state.keyPairTarget })
    state.keyPairSource = ''
    state.keyPairTarget = ''
    render(container)
  }, { disabled: !state.keyPairSource || !state.keyPairTarget || state.keyPairs.length >= 8 }))
  actions.append(button(state.busy ? 'Creando…' : 'Crear relación', 'data-native-button', null, { type: 'submit', disabled: state.busy || !state.keyPairs.length }))
  form.append(actions)
  if (state.keyPairs.length) {
    const pairs = element('ul', 'related-native-key-pairs')
    state.keyPairs.forEach((pair, index) => {
      const item = element('li')
      item.append(element('span', '', `${pair.source} = ${pair.target}`), button('Quitar', 'data-native-button data-native-button--subtle', () => { state.keyPairs.splice(index, 1); render(container) }))
      pairs.append(item)
    })
    form.append(pairs)
  }
  form.addEventListener('submit', (event) => { void createRelation(container, event) })
  box.append(form)
  return box
}

function renderBrowse(container) {
  const card = element('section', 'data-native-card')
  const heading = element('div', 'data-native-preview-heading')
  heading.append(element('div'))
  heading.firstChild.append(element('span', 'data-native-kicker', 'EXPLORACIÓN DE SOLO LECTURA'), element('h2', '', 'Registros de tablas'))
  const tableSelect = selectInput('table', state.catalog.tables.map((item) => item.name), state.table)
  tableSelect.addEventListener('change', () => { void selectTable(container, tableSelect.value) })
  heading.append(field('Tabla', tableSelect, 'native-field'))
  card.append(heading)
  const toolbar = element('div', 'data-native-toolbar')
  const search = textInput({ name: 'related-search', value: state.search, type: 'search', placeholder: 'Buscar en la tabla…', maxLength: 200 })
  search.addEventListener('input', () => {
    state.search = search.value.slice(0, 200)
    state.page = 1
    state.selectedRow = null
    state.relatedRows = null
    startRowsQuery(container, 1, { preserveSearchFocus: true })
  })
  const label = element('label', 'data-native-search')
  label.append(element('span', '', '⌕'), search)
  toolbar.append(label, element('span', '', state.rowsBusy ? 'Consultando…' : `${(state.tableRows?.total_rows ?? 0).toLocaleString('es')} filas`))
  card.append(toolbar)
  const columns = element('details', 'related-native-columns')
  const selectedCount = state.selectedBrowseColumns.length
  columns.append(element('summary', '', `Columnas visibles: ${selectedCount} de ${state.baseColumns.length} · máximo ${MAX_BROWSE_COLUMNS}`))
  const list = element('div', 'integration-native-column-list')
  for (const column of state.baseColumns) {
    const checked = state.selectedBrowseColumns.includes(column.Columna)
    const option = element('label', 'integration-native-column-option')
    const checkbox = document.createElement('input')
    checkbox.type = 'checkbox'
    checkbox.checked = checked
    checkbox.disabled = checked ? selectedCount <= 1 : selectedCount >= MAX_BROWSE_COLUMNS
    checkbox.addEventListener('change', () => {
      state.selectedBrowseColumns = checkbox.checked
        ? [...state.selectedBrowseColumns, column.Columna]
        : state.selectedBrowseColumns.filter((item) => item !== column.Columna)
      state.page = 1
      state.selectedRow = null
      state.relatedRows = null
      startRowsQuery(container, 1)
    })
    option.append(checkbox, element('span', '', column.Columna), element('small', '', column['Tipo de dato']))
    list.append(option)
  }
  columns.append(list)
  card.append(columns)
  if (state.error) card.append(feedback('error', state.error))
  if (state.tableRows) {
    card.append(dataTable(state.tableRows.columns, state.tableRows.records, {
      emptyText: 'No hay filas que coincidan con la búsqueda.',
      onRowClick: (record) => {
        state.selectedRow = record
        render(container)
      },
    }))
    const pager = element('div', 'data-native-pagination')
    pager.append(element('span', '', `Página ${state.tableRows.page} de ${Math.max(state.tableRows.total_pages, 1)}`))
    const pages = element('div', 'data-native-pagination-controls')
    pages.append(button('‹', 'data-native-page-button', () => startRowsQuery(container, Math.max(1, state.page - 1)), { disabled: state.rowsBusy || state.page <= 1, ariaLabel: 'Página anterior' }))
    pages.append(button('›', 'data-native-page-button', () => startRowsQuery(container, state.page + 1), { disabled: state.rowsBusy || state.page >= state.tableRows.total_pages, ariaLabel: 'Página siguiente' }))
    pager.append(pages)
    card.append(pager)
  } else if (state.rowsBusy) card.append(feedback('info', 'Consultando filas de solo lectura…'))

  const links = relationLinks()
  if (links.length) {
    const navigation = element('section', 'related-native-navigation')
    navigation.append(element('h3', '', state.selectedRow ? 'Navegar desde la fila seleccionada' : 'Selecciona una fila para abrir sus tablas relacionadas'))
    if (state.selectedRow) {
      for (const link of links) {
        const values = link.baseColumns.map((column) => `${column}=${String(state.selectedRow[column] ?? '—')}`).join(', ')
        navigation.append(button(`Abrir ${link.targetTable} · ${values}`, 'data-native-button data-native-button--outline', () => { void openRelated(container, link) }))
      }
    }
    card.append(navigation)
  }
  if (state.relatedRows) {
    const related = element('section', 'related-native-child')
    related.append(element('span', 'data-native-kicker', 'RESULTADO RELACIONADO'), element('h3', '', state.relatedRows.table), element('p', '', `Filtrado por ${Object.entries(state.relatedRows.filters).map(([key, value]) => `${key}=${String(value)}`).join(', ')}`))
    related.append(dataTable(state.relatedRows.columns, state.relatedRows.records, { emptyText: 'No se encontraron registros relacionados.' }))
    if (state.relatedRows.records.length === state.relatedRows.limit) related.append(element('p', 'data-native-footnote', `La navegación está limitada a ${state.relatedRows.limit} filas.`))
    card.append(related)
  }
  container.append(card)
}

function renderJoin(container) {
  const card = element('section', 'data-native-card')
  const heading = element('div', 'data-native-preview-heading')
  heading.append(element('div'))
  heading.firstChild.append(element('span', 'data-native-kicker', 'CONSULTA SQL CONSTRUIDA'), element('h2', '', 'Vista previa de unión'))
  const tableSelect = selectInput('join-table', state.catalog.tables.map((item) => item.name), state.table)
  tableSelect.addEventListener('change', () => { void selectTable(container, tableSelect.value) })
  heading.append(field('Tabla base', tableSelect, 'native-field'))
  card.append(heading, element('p', 'related-native-note', 'La vista previa devuelve hasta 200 filas; el motor heredado limita la ejecución completa a 50.000.'))
  const base = element('section', 'related-native-column-picker')
  base.append(element('h3', '', `Columnas de ${state.table}`))
  const baseList = element('div', 'integration-native-column-list')
  for (const column of state.baseColumns) {
    const option = element('label', 'integration-native-column-option')
    const checkbox = document.createElement('input')
    checkbox.type = 'checkbox'
    checkbox.checked = state.selectedBaseColumns.includes(column.Columna)
    checkbox.addEventListener('change', () => {
      state.selectedBaseColumns = checkbox.checked ? [...state.selectedBaseColumns, column.Columna] : state.selectedBaseColumns.filter((item) => item !== column.Columna)
      state.joinPreview = null
      render(container)
    })
    option.append(checkbox, element('span', '', column.Columna), element('small', '', column['Tipo de dato']))
    baseList.append(option)
  }
  base.append(baseList)
  card.append(base)

  const addJoin = element('div', 'related-native-add-join')
  const joins = relationLinks()
  const joinSelect = selectInput('join-relation', [
    { value: '', label: 'Añadir una relación…' },
    ...joins.filter((link) => !state.joinConfigs.some((item) => item.relationId === link.relation.id)).map((link) => ({ value: link.relation.id, label: `${link.targetTable} · ${link.relation.card}` })),
  ], '')
  joinSelect.addEventListener('change', () => { if (joinSelect.value) void addJoin(container, joinSelect.value) })
  addJoin.append(field('Tabla relacionada', joinSelect, 'native-field'))
  card.append(addJoin)

  for (const config of state.joinConfigs) {
    const link = joins.find((item) => item.relation.id === config.relationId)
    const join = element('article', 'related-native-join-card')
    const title = element('div', 'integration-native-config-head')
    title.append(element('div'))
    title.firstChild.append(element('h3', '', config.targetTable), element('p', '', link ? columnsForRelation(link.relation) : ''))
    title.append(button('Quitar', 'data-native-button data-native-button--subtle', () => {
      state.joinConfigs = state.joinConfigs.filter((item) => item.relationId !== config.relationId)
      state.joinPreview = null
      render(container)
    }))
    join.append(title)
    const joinType = selectInput('join-type', [{ value: 'left', label: 'LEFT JOIN · conserva filas base' }, { value: 'inner', label: 'INNER JOIN · solo coincidencias' }], config.joinType)
    joinType.addEventListener('change', () => {
      config.joinType = joinType.value
      state.joinPreview = null
    })
    join.append(field('Tipo de unión', joinType, 'native-field'))
    if (link?.oneToMany) join.append(feedback('info', 'La relación puede repetir filas base. Usa agregación si necesitas una fila por registro.'))
    const targetColumns = element('div', 'integration-native-column-list')
    for (const column of config.columns) {
      const numeric = /int|numeric|decimal|float|double|real|number|money/i.test(column['Tipo de dato'])
      const selected = config.selectedColumns.includes(column.Columna)
      const row = element('div', 'related-native-join-column')
      const label = element('label', 'integration-native-column-option')
      const checkbox = document.createElement('input')
      checkbox.type = 'checkbox'
      checkbox.checked = selected
      checkbox.addEventListener('change', () => {
        config.selectedColumns = checkbox.checked ? [...config.selectedColumns, column.Columna] : config.selectedColumns.filter((item) => item !== column.Columna)
        delete config.aggregations[column.Columna]
        state.joinPreview = null
        render(container)
      })
      label.append(checkbox, element('span', '', column.Columna), element('small', '', column['Tipo de dato']))
      row.append(label)
      if (link?.oneToMany && selected) {
        const options = numeric ? AGGREGATIONS : TEXT_AGGREGATIONS
        const aggregate = selectInput('aggregate', [{ value: '', label: 'Sin agregar' }, ...options.map((value) => ({ value, label: value }))], config.aggregations[column.Columna] ?? '')
        aggregate.setAttribute('aria-label', `Agregación para ${column.Columna}`)
        aggregate.addEventListener('change', () => {
          if (aggregate.value) config.aggregations[column.Columna] = aggregate.value
          else delete config.aggregations[column.Columna]
          state.joinPreview = null
        })
        row.append(aggregate)
      }
      targetColumns.append(row)
    }
    join.append(targetColumns)
    card.append(join)
  }
  card.append(button(state.busy ? 'Generando…' : 'Generar vista previa', 'data-native-button', () => { void previewJoin(container) }, { disabled: state.busy || !state.joinConfigs.length }))
  if (state.joinPreview) {
    const result = element('section', 'related-native-join-result')
    const stats = element('div', 'related-native-stats')
    stats.append(element('span', '', `Filas de base: ${state.joinPreview.base_rows.toLocaleString('es')}`), element('span', '', `Filas unidas: ${state.joinPreview.total_rows.toLocaleString('es')}`), element('span', '', `Vista: ${state.joinPreview.records.length.toLocaleString('es')}`))
    result.append(stats)
    if (state.joinPreview.total_rows > state.joinPreview.base_rows) result.append(feedback('info', 'El resultado multiplica filas de la tabla base; revisa las agregaciones de las relaciones uno a muchos.'))
    if (state.joinPreview.total_rows > state.joinPreview.row_limit) result.append(feedback('error', `La unión supera el máximo de ${state.joinPreview.row_limit.toLocaleString('es')} filas del motor AREX.`))
    result.append(dataTable(state.joinPreview.columns, state.joinPreview.records, { emptyText: 'La unión no devolvió filas.' }))
    const sql = element('details', 'related-native-sql')
    sql.append(element('summary', '', 'Ver consulta generada'), element('pre', '', state.joinPreview.sql))
    result.append(sql, element('p', 'data-native-footnote', 'Esta etapa permite revisar la unión. Publicarla como fuente para Datos lineal y Dashboard requiere completar la persistencia/transferencia de fuentes SQL.'))
    card.append(result)
  }
  container.append(card)
}

function renderMap(container) {
  const card = element('section', 'data-native-card')
  card.append(element('span', 'data-native-kicker', 'MAPA DEL ESQUEMA'), element('h2', '', 'Tablas y relaciones'), element('p', '', 'Representación textual basada en relaciones detectadas y guardadas para esta sesión.'))
  if (!state.catalog.relations.length) card.append(element('p', 'related-native-empty-copy', 'No hay relaciones disponibles para mostrar en este esquema.'))
  else {
    const names = [...new Set(state.catalog.relations.flatMap((item) => [item.tab_o, item.tab_d]))]
    const nodes = element('div', 'related-native-map-nodes')
    names.forEach((name) => nodes.append(element('span', '', name)))
    card.append(nodes)
    const edges = element('div', 'related-native-map-edges')
    for (const relation of state.catalog.relations) {
      const item = element('article', '')
      item.append(element('strong', '', relation.tab_o), element('span', '', '→'), element('strong', '', relation.tab_d), element('small', '', `${relation.cols_o.join(', ')} = ${relation.cols_d.join(', ')} · ${relation.card} · ${relation.origen}`))
      edges.append(item)
    }
    card.append(edges)
  }
  container.append(card)
}

function renderCatalog(container) {
  const catalog = state.catalog
  if (!catalog) {
    if (state.busy) container.append(feedback('info', 'Leyendo catálogo SQL…'))
    else container.append(element('section', 'data-native-empty', 'Conecta una base de datos autorizada para consultar el catálogo real.'))
    return
  }
  const summary = element('div', 'related-native-summary')
  summary.append(element('div', '', `Tablas y vistas: ${catalog.table_count.toLocaleString('es')}`), element('div', '', `Relaciones declaradas: ${catalog.declared_count.toLocaleString('es')}`), element('div', '', `Relaciones manuales: ${catalog.manual_count.toLocaleString('es')}`))
  container.append(summary)
  if (catalog.foreign_key_error) container.append(feedback('info', `${catalog.foreign_key_error} Puedes definir relaciones manualmente.`))
  const tabs = element('nav', 'related-native-tabs')
  tabs.setAttribute('aria-label', 'Vistas de tablas relacionadas')
  for (const [value, label] of [['relations', 'Relaciones'], ['browse', 'Navegar'], ['join', 'Unir tablas'], ['map', 'Mapa']]) {
    tabs.append(button(label, `related-native-tab${state.view === value ? ' related-native-tab--active' : ''}`, () => {
      state.view = value
      state.error = ''
      render(container)
      if (value === 'browse' && state.table && state.selectedBrowseColumns.length) startRowsQuery(container, 1)
    }))
  }
  container.append(tabs)
  if (state.view === 'relations') renderRelations(container)
  else if (state.view === 'browse') renderBrowse(container)
  else if (state.view === 'join') renderJoin(container)
  else renderMap(container)
}

function render(container) {
  container.replaceChildren()
  const header = element('header', 'data-native-heading')
  header.append(element('p', 'data-native-eyebrow', 'AREX 2.0 · MODELO RELACIONAL'), element('h1', '', 'Tablas relacionadas'), element('p', '', 'Explora relaciones SQL, navega entre registros y prepara vistas previas sin alterar las tablas de origen.'))
  container.append(header)
  renderConnectionControls(container)
  if (!state.connectionId) {
    const empty = element('section', 'data-native-empty')
    const description = element('p', '', 'El catálogo, esquemas y relaciones se consultarán en el motor SQL real; no se muestran datos de ejemplo. Abre Configuraciones para conectar una base de datos.')
    empty.append(element('span', 'data-native-empty-icon', '⌘'), element('h2', '', 'Conecta una base de datos autorizada'), description)
    container.append(empty)
    return
  }
  if (!state.catalog) {
    if (state.busy) container.append(feedback('info', 'Leyendo catálogo…'))
    return
  }
  renderCatalog(container)
}

export function renderRelatedTables(container, accessToken) {
  bindAgent('tablas-relacionadas', () => ({ connection_id: state.connectionId || undefined }), {
    
  })
  state.accessToken = accessToken
  render(container)
  if (!state.initialized) {
    state.initialized = true
    void loadConnections(container)
  }
}

export function disposeRelatedTables() {
  unbindAgent()
  const previous = state
  state = emptyState()
  previous.rowController?.abort()
  window.clearTimeout(previous.rowTimer)
}