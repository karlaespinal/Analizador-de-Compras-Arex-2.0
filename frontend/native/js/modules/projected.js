import { saveControls, spacePicker } from './workspace.js'
import { driveInfo, drivePanel, refreshDrive, commitDrive, releaseCandidate } from './google-drive.js'
import { diagnosis, feedControls, planControls } from './procurement.js'
import { detailActions } from '../services/projected-actions.js'
import { bindAgent, unbindAgent, rememberProjection, activeProjection } from '../services/agent.js'
import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { getActiveAnalysis, getActiveDataset, setActiveAnalysis, setActiveDataset } from '../services/active-dataset.js'
import { getActiveCompanyId } from '../services/active-company.js'
import { navigate } from '../core/router.js'
import { downloadFile, requestApi, uploadFile } from '../services/api-client.js'

const PAGE_SIZE_OPTIONS = [25, 50, 100, 250, 500]
const FILTER_DIMENSIONS = [
  ['marca', 'Marcas', 'Todas las marcas'],
  ['categoria_abc', 'Categoría ABC', 'Todas las categorías'],
  ['familia', 'Familia', 'Todas las familias'],
]
const mappingFields = [
  ['codigo', 'Código / SKU'], ['descripcion', 'Descripción'], ['similar', 'Código similar / equivalencia'],
  ['stock', 'Stock actual'], ['transito', 'Tránsito'], ['compra', 'Compras abiertas (informativo)'],
  ['pendiente_despacho', 'Pendiente de despacho'], ['min_pedido_proveedor', 'Mínimo por proveedor'],
  ['multiplo_proveedor', 'Múltiplo del proveedor'], ['minimo', 'Stock mínimo'], ['maximo', 'Stock máximo'],
  ['leadtime', 'Lead time (días)'], ['venta_prom', 'Venta promedio mensual'], ['prediccion', 'Predicción mensual'],
  ['costo', 'Costo unitario'], ['precio_venta', 'Precio de venta'], ['abc_sistema', 'Categoría ABC del sistema'],
  ['marca', 'Marca'], ['numero_interno', 'Número interno'], ['fecha_llegada', 'Fecha prevista de llegada'],
  ['fecha_snapshot', 'Fecha del snapshot'], ['almacen', 'Almacén'],
  ['descripcion_en', 'Descripción en inglés'],
]
const publishedFields = [
  ['familia','Familia'], ['categoria','Categoría'], ['proveedor','Proveedor'], ['unidad','Unidad'],
  ['moneda','Moneda'], ['fisico','Inventario físico'], ['reservado','Reservado'], ['comprometido','Comprometido (informativo)'],
  ['valor_inventario','Valor del inventario'], ['identidad','Estado de identidad'], ['maestro','Código maestro'],
]
const projectedRoles = new Set([...mappingFields, ...publishedFields].map(([role]) => role))

function projectedMapping(mapping) {
  return Object.fromEntries(Object.entries(mapping ?? {}).filter(([role]) => projectedRoles.has(role)))
}

function defaultConfig() {
  return {
    agrupar: true,
    consolidar_equivalentes: false,
    usar_efectividad: true,
    efectividad_min: 50,
    usar_pendiente: true,
    usar_abc: true,
    abc_base: 'Unidades vendidas',
    abc_origen: 'Calculada por Arex',
    hist: 12,
    ventas_ultimo: null,
    ventas_actual: null,
    seguridad: 20,
    servicio: 95,
    leadtime: 7,
    min_pedido: 0,
    multiplo: 1,
    usar_maximo: true,
    transito_en_stock: false,
    politica_snapshot: 'as_published',
    fecha_corte: null,
    confirmar_granularidad_aditiva: false,
    aceptar_ventas_nulas_como_cero: false,
    aceptar_stock_nulo_como_cero: false,
  }
}

function emptyState() {
  return {
    accessToken: '', initialized: false, sourceType: 'dataset', preview: null,
    publishedModels: [], publishedVersions: [], publishedContext: null, publishedSource: null,
    publishedModelId: '', publishedVersion: '', publishedSourceId: '', mappingSuggestions: null,
    publishedPreview: null, publishedLoading: false, publishedGeneration: 0,
    sheet: '', headerRow: 1, connections: [], connectionId: '', schema: '',
    catalog: null, table: '', inspection: null, mapping: {}, config: defaultConfig(),
    selectedCodes: new Set(), selectionVersion: '', calculation: null, query: null, order: null, descending: true, search: '', onlyPurchase: false,
    filters: { marca: '', categoria_abc: '', familia: '' }, filterOptions: {},
    page: 1, pageSize: 100, tableExpanded: false,
    busy: false, hydrating: false, tableBusy: false, exportBusy: '', exportError: '', configExpanded: false, error: '', sourceError: '', tableError: '', publicationNotice: '',
    companyId: getActiveCompanyId() ?? '', validation: null,
    queryTimer: undefined, queryController: undefined, catalogController: undefined,
    inspectionController: undefined, calculationGeneration: 0,
  }
}

let state = emptyState()
let expandedContainer = null


function closeExpandedTable() {
  state.tableExpanded = false
  expandedContainer = null
  document.body.classList.remove('projected-table-expanded')
  document.removeEventListener('keydown', handleExpandedTableKeydown)
}

function handleExpandedTableKeydown(event) {
  if (event.key !== 'Escape' || !state.tableExpanded || !expandedContainer) return
  const container = expandedContainer
  closeExpandedTable()
  render(container)
}

function setTableExpanded(container, expanded) {
  if (expanded) {
    state.tableExpanded = true
    expandedContainer = container
    document.body.classList.add('projected-table-expanded')
    document.addEventListener('keydown', handleExpandedTableKeydown)
  } else closeExpandedTable()
  render(container)
}

function connectionPath(connectionId, suffix = '') {
  return `/api/v1/related-tables/connections/${encodeURIComponent(connectionId)}${suffix}`
}

function schemaQuery(schema) {
  return schema ? `?schema=${encodeURIComponent(schema)}` : ''
}

function deleteResult(resultId, token) {
  if (!resultId || !token) return Promise.resolve()
  return requestApi(`/api/v1/projected/results/${encodeURIComponent(resultId)}`, { method: 'DELETE', token }).catch(() => undefined)
}

function clearCalculation(current = state) {
  const resultId = current.calculation?.result_id
  rememberProjection(null)
  current.calculation = null
  current.lineal = null
  current.query = null
  current.order = null
  current.filters = { marca: '', categoria_abc: '', familia: '' }
  current.filterOptions = {}
  closeExpandedTable()
  current.tableBusy = false
  current.tableError = ''
  current.queryController?.abort()
  current.calculationGeneration += 1
  window.clearTimeout(current.queryTimer)
  current.queryController = undefined
  current.queryTimer = undefined
  void deleteResult(resultId, current.accessToken)
}

function updateConfig(container, name, value) {
  state.config = { ...state.config, [name]: value }
  clearCalculation(state)
  render(container)
  void persistSettings(state)
}

function invalidateSource(current = state) {
  clearCalculation(current)
  current.error = ''
}

async function loadCatalog(container) {
  const current = state
  if (!current.connectionId || current.sourceType !== 'sql') return
  current.catalogController?.abort()
  const controller = new AbortController()
  current.catalogController = controller
  current.catalog = null
  current.sourceError = ''
  render(container)
  try {
    const catalog = await requestApi(connectionPath(current.connectionId, `/catalog${schemaQuery(current.schema)}`), { token: current.accessToken, signal: controller.signal })
    if (state !== current || controller.signal.aborted || current.sourceType !== 'sql') return
    current.catalog = catalog
    const names = catalog.tables.map((item) => item.name)
    current.table = names.includes(current.table) ? current.table : names[0] ?? ''
    if (current.table) await inspectTable(current, current.table)
  } catch (error) {
    if (state === current && !controller.signal.aborted) current.sourceError = error instanceof Error ? error.message : 'No se pudo consultar el catálogo SQL.'
  } finally {
    if (state === current && !controller.signal.aborted) render(container)
  }
}

async function inspectTable(current, table) {
  current.inspectionController?.abort()
  const controller = new AbortController()
  current.inspectionController = controller
  const result = await requestApi('/api/v1/projected/inspect-sql', {
    method: 'POST', token: current.accessToken,
    body: { connection_id: current.connectionId, schema: current.schema || null, table },
    signal: controller.signal,
  })
  if (state !== current || controller.signal.aborted || current.sourceType !== 'sql' || current.table !== table) return
  current.inspection = result
  current.mapping = projectedMapping(result.mapping)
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
    if (state === current && current.sourceType === 'sql') {
      current.sourceError = error instanceof Error ? error.message : 'No se pudieron consultar las conexiones SQL.'
      render(container)
    }
  }
}

function publishedPath(modelId, version = '', suffix = '') {
  return `/api/v1/projected/published-models/${encodeURIComponent(modelId)}/versions/${encodeURIComponent(version)}${suffix}`
}

async function loadPublishedModels(container, offset = 0) {
  const current = state
  const generation = ++current.publishedGeneration
  current.publishedLoading = true
  current.sourceError = ''
  render(container)
  try {
    const query = new URLSearchParams({ offset: String(offset), limit: '100', search: current.modelSearch ?? '' })
    const catalog = await requestApi(`/api/v1/projected/published-models?${query}`, {
      token: current.accessToken, companyId: current.companyId || null,
    })
    if (state !== current || generation !== current.publishedGeneration) return
    current.modelTotal = catalog.total
    current.modelOffset = offset
    current.publishedModels = catalog.items ?? []
  } catch (error) {
    if (state === current && generation === current.publishedGeneration) current.sourceError = error.message
  } finally {
    if (state === current && generation === current.publishedGeneration) {
      current.publishedLoading = false
      render(container)
    }
  }
}

async function loadPublishedSelection(container, modelId, requestedVersion = '', sourceId = '') {
  const current = state
  const generation = ++current.publishedGeneration
  current.publishedModelId = modelId
  current.publishedVersion = ''
  current.publishedSourceId = ''
  current.publishedContext = null
  current.publishedSource = null
  current.mappingSuggestions = null
  current.publishedPreview = null
  current.mapping = {}
  current.config = defaultConfig()
  current.validation = null
  current.sourceError = ''
  invalidateSource(current)
  if (!modelId) { render(container); return }
  current.publishedLoading = true
  render(container)
  try {
    const versions = await requestApi(`/api/v1/projected/published-models/${encodeURIComponent(modelId)}/versions`, {
      token: current.accessToken, companyId: current.companyId || null,
    })
    if (state !== current || generation !== current.publishedGeneration) return
    current.publishedVersions = versions
    const selectedModel = current.publishedModels.find((item) => item.model_id === modelId)
    const version = Number(requestedVersion || selectedModel?.current_version || versions[0]?.version || 0)
    if (!version) throw new Error('El modelo no tiene versiones publicadas disponibles.')
    const context = await requestApi(publishedPath(modelId, version), {
      token: current.accessToken, companyId: current.companyId || null,
    })
    if (state !== current || generation !== current.publishedGeneration) return
    current.publishedVersion = String(version)
    current.publishedContext = context
    const source = context.sources.find((item) => item.source_id === sourceId)
      ?? context.sources.find((item) => item.availability === 'available')
    if (source) await loadPublishedSource(container, source.source_id, generation)
  } catch (error) {
    if (state === current && generation === current.publishedGeneration) current.sourceError = error.message
  } finally {
    if (state === current && generation === current.publishedGeneration) {
      current.publishedLoading = false
      render(container)
    }
  }
}

async function loadPublishedSource(container, sourceId, parentGeneration = state.publishedGeneration) {
  const current = state
  const context = current.publishedContext
  const source = context?.sources.find((item) => item.source_id === sourceId)
  if (!source || source.availability !== 'available') {
    current.sourceError = 'La fuente seleccionada no está disponible dentro de los límites seguros de Proyectado.'
    current.publishedSource = null
    render(container)
    return
  }
  current.publishedSourceId = sourceId
  current.publishedSource = source
  current.mappingSuggestions = null
  current.publishedPreview = null
  current.mapping = {}
  current.config = defaultConfig()
  current.validation = null
  current.sourceError = ''
  invalidateSource(current)
  const query = new URLSearchParams({
    expected_snapshot_sha256: context.model.snapshot_sha256,
    company_id: current.companyId || '',
    source_type: 'published_model',
    model_id: current.publishedModelId,
    model_version: current.publishedVersion,
    source_id: sourceId,
  })
  try {
    const [suggestions, settings] = await Promise.all([
      requestApi(`${publishedPath(current.publishedModelId, current.publishedVersion, `/sources/${encodeURIComponent(sourceId)}/mapping-suggestions`)}?${new URLSearchParams({ expected_snapshot_sha256: context.model.snapshot_sha256 })}`, {
        token: current.accessToken, companyId: current.companyId || null,
      }),
      current.companyId ? requestApi(`/api/v1/projected/settings?${query}`, {
        token: current.accessToken, companyId: current.companyId || null,
      }) : Promise.resolve({}),
    ])
    if (state !== current || parentGeneration !== current.publishedGeneration || current.publishedSourceId !== sourceId) return
    current.mappingSuggestions = suggestions
    if (settings.has_saved_mapping) current.mapping = projectedMapping(settings.mapping)
    current.config = { ...defaultConfig(), ...(settings.config ?? {}), forecast_id: null }
  } catch (error) {
    if (state === current && parentGeneration === current.publishedGeneration) current.sourceError = error.message
  }
  if (state === current && parentGeneration === current.publishedGeneration) render(container)
}

async function previewPublishedSource(container) {
  const current = state
  if (!current.publishedSource || !current.publishedContext) return
  current.publishedLoading = true
  render(container)
  try {
    const query = new URLSearchParams({
      expected_snapshot_sha256: current.publishedContext.model.snapshot_sha256,
      offset: '0', limit: '20',
    })
    current.publishedPreview = await requestApi(
      `${publishedPath(current.publishedModelId, current.publishedVersion, `/sources/${encodeURIComponent(current.publishedSourceId)}/preview`)}?${query}`,
      { token: current.accessToken, companyId: current.companyId || null },
    )
  } catch (error) {
    current.sourceError = error.message
  } finally {
    if (state === current) { current.publishedLoading = false; render(container) }
  }
}

async function loadActiveDataset(container, activeSource) {
  const current = state
  current.hydrating = true
  current.sourceType = 'dataset'
  current.preview = null
  current.mapping = {}
  current.companyId = activeSource.company_id || getActiveCompanyId() || ''
  current.config = defaultConfig()
  current.sourceError = ''
  render(container)
  try {
    const metadata = await requestApi(`/api/v1/data/metadata/${encodeURIComponent(activeSource.dataset_id)}`, { token: current.accessToken })
    if (state !== current || getActiveDataset()?.dataset_id !== activeSource.dataset_id) return
    current.preview = {
      ...metadata,
      selected_sheet: activeSource.selected_sheet ?? metadata.selected_sheet,
      header_row: activeSource.header_row ?? metadata.header_row,
    }
    current.sheet = current.preview.selected_sheet ?? ''
    current.headerRow = current.preview.header_row
    current.mapping = { ...projectedMapping(metadata.mapping), ...projectedMapping(activeSource.mapping) }
    current.companyId = activeSource.company_id || getActiveCompanyId() || ''
    if (current.companyId) {
      const query = new URLSearchParams({ company_id: current.companyId, dataset_id: activeSource.dataset_id })
      const settings = await requestApi(`/api/v1/projected/settings?${query}`, { token: current.accessToken })
      if (state !== current || getActiveDataset()?.dataset_id !== activeSource.dataset_id) return
      current.config = { ...defaultConfig(), ...(settings.config ?? {}) }
      if (settings.has_saved_mapping) current.mapping = { ...projectedMapping(metadata.mapping), ...projectedMapping(settings.mapping) }
    }
    const saved = activeProjection()
    if (saved && saved.calculation.source_id === activeSource.dataset_id) {
      current.calculation = saved.calculation
      current.config = saved.calculation.config
      current.mapping = saved.calculation.mapping
      current.publication = saved.publication
      void loadResultPage(container, 1)
    }
    current.publicationNotice = activeSource.notice ?? ''
  } catch (error) {
    if (state === current) current.sourceError = error instanceof Error ? error.message : 'No se pudo recuperar la fuente de Datos Lineal.'
  } finally {
    if (state === current) {
      current.hydrating = false
      render(container)
    }
  }
}

async function persistSettings(current = state) {
  const companyId = current.companyId || getActiveCompanyId()
  if (!companyId) return
  let body
  if (current.sourceType === 'dataset') {
    const datasetId = current.preview?.dataset_id
    if (!datasetId) return
    body = { company_id: companyId, dataset_id: datasetId, source_type: 'dataset', mapping: current.mapping, config: current.config }
  } else if (current.sourceType === 'published_model' && current.publishedSource && current.publishedContext) {
    body = {
      company_id: companyId,
      source_type: 'published_model',
      model_id: current.publishedModelId,
      model_version: Number(current.publishedVersion),
      source_id: current.publishedSourceId,
      expected_snapshot_sha256: current.publishedContext.model.snapshot_sha256,
      mapping: current.mapping,
      config: current.config,
    }
  } else return
  try {
    await requestApi('/api/v1/projected/settings', {
      method: 'PUT',
      token: current.accessToken,
      companyId,
      body,
    })
  } catch (error) {
    if (state === current) {
      current.error = error instanceof Error ? error.message : 'No se pudo guardar la configuración de Proyectado.'
    }
  }
}

function changeSource(container, next) {
  const current = state
  if (current.sourceType === next) return
  if (next === 'sql') {
    current.catalogController?.abort()
    current.inspectionController?.abort()
    current.mapping = {}
  } else {
    current.catalogController?.abort()
    current.inspectionController?.abort()
    current.catalog = null
    current.inspection = null
  }
  if (current.sourceType === 'published_model') {
    current.config = defaultConfig()
    current.mapping = {}
    current.validation = null
  }
  current.sourceType = next
  current.schema = ''
  current.table = ''
  current.sourceError = ''
  invalidateSource(current)
  render(container)
  if (next === 'sql' && current.connectionId) void loadCatalog(container)
  if (next === 'dataset') {
    const activeSource = getActiveDataset()
    if (activeSource) void loadActiveDataset(container, activeSource)
  }
  if (next === 'published_model') void loadPublishedModels(container)
}

async function calculate(container, event, updatingDrive = false) {
  event.preventDefault()
  const current = state
  current.error = ''
  if (!current.accessToken) {
    current.error = 'No se encontró una sesión válida. Vuelve a iniciar sesión.'
    render(container)
    return
  }
  let request
  if (current.sourceType === 'dataset') {
    const activeSource = getActiveDataset()
    const ready = current.preview?.dataset_id && current.preview.dataset_id === activeSource?.dataset_id
    if (!ready || current.hydrating) {
      current.error = 'Envía primero una fuente desde Datos Lineal y espera a que se recupere su vista previa.'
      render(container)
      return
    }
    request = { source_type: 'dataset', dataset_id: current.preview.dataset_id, mapping: projectedMapping(current.mapping), config: current.config }
  } else if (current.sourceType === 'published_model') {
    if (!current.publishedContext || !current.publishedSource) {
      current.error = 'Selecciona un modelo publicado, una versión y una fuente compatible.'
      render(container)
      return
    }
    request = {
      source_type: 'published_model',
      model_id: current.publishedModelId,
      model_version: Number(current.publishedVersion),
      source_id: current.publishedSourceId,
      expected_snapshot_sha256: current.publishedContext.model.snapshot_sha256,
      mapping: projectedMapping(current.mapping),
      config: current.config,
    }
  } else {
    if (!current.connectionId || !current.table || !current.inspection) {
      current.error = 'Selecciona una conexión y tabla SQL, y espera a que se carguen sus columnas.'
      render(container)
      return
    }
    request = { source_type: 'sql', connection_id: current.connectionId, schema: current.schema || null, table: current.table, mapping: projectedMapping(current.mapping), config: current.config }
  }
  current.companyId = current.companyId || getActiveCompanyId() || ''
  if (current.companyId) request.company_id = current.companyId
  current.busy = true
  current.publicationNotice = ''
  current.page = 1
  current.search = ''
  current.onlyPurchase = false
  if (!updatingDrive) clearCalculation(current)
  let candidate, replacement, proposed
  const generation = current.calculationGeneration
  render(container)
  try {
    if (updatingDrive) {
      candidate = await refreshDrive(current.accessToken, getActiveDataset())
      if (state !== current || generation !== current.calculationGeneration) return
      if (!candidate) { current.publicationNotice = 'La fuente ya está actualizada.'; return }
      request.dataset_id = candidate.dataset_id
    }
    const validation = await requestApi('/api/v1/projected/validate', { method: 'POST', token: current.accessToken, body: request })
    current.validation = validation
    if (!validation.valid) {
      const missing = (validation.missing_required ?? []).map((item) => item.label).join(', ')
      current.error = missing
        ? `Completa o confirma los requisitos antes de calcular: ${missing}.`
        : validation.warnings?.join(' ') || 'La fuente no está preparada para Proyectado.'
      render(container)
      return
    }
    if (request.source_type === 'published_model') {
      if (state !== current || current.calculationGeneration !== generation) return
      if (!window.confirm('Diagnóstico previo\n' + diagnosis(validation) + '\n¿Confirmas los mapeos y las advertencias para calcular?')) return
      request.confirmar_diagnostico = true
      if (request.config.forecast_id) {
        if (!window.confirm('¿Sustituir solo la demanda mensual por el pronóstico seleccionado? Se mantienen las reglas de seguridad e inventario.')) return
        request.confirmar_pronostico = true
      }
    }
    const calculation = await requestApi('/api/v1/projected/calculate', { method: 'POST', token: current.accessToken, body: request })
    if (state !== current || current.calculationGeneration !== generation) {
      await deleteResult(calculation.result_id, current.accessToken)
      return
    }
    if (updatingDrive) proposed = calculation
    else current.calculation = calculation
    const activeAnalysis = getActiveAnalysis()
    const replaceId = updatingDrive || current.sourceType === 'published_model' ? null : (activeAnalysis?.dataset_id ?? null)
    const publishPath = `/api/v1/projected/results/${encodeURIComponent(calculation.result_id)}/publish${replaceId ? `?replace_dataset_id=${encodeURIComponent(replaceId)}` : ''}`
    try {
      const published = await requestApi(publishPath, { method: 'POST', token: current.accessToken })
      if (updatingDrive) {
        replacement = { ...published, company_id: current.companyId }
        if (state !== current || generation !== current.calculationGeneration) return
        await commitDrive(current.accessToken, candidate)
        if (state !== current || generation !== current.calculationGeneration) return
        const previous = current.calculation
        current.preview = candidate
        current.calculation = calculation
        current.queryController?.abort()
        current.query = current.lineal = null
        setActiveDataset(candidate)
        proposed = replacement = null
        if (previous) void deleteResult(previous.result_id, current.accessToken)
      }
      current.publication = published.dataset_id
      rememberProjection(calculation, current.publication)
      setActiveAnalysis({ ...published, company_id: current.companyId })
      if (state === current && current.calculationGeneration === generation) {
        current.publicationNotice = 'Resultado publicado para Dashboard y análisis posteriores; la fuente original de Datos Lineal se conserva intacta.'
      }
    } catch (error) {
      if (state === current && current.calculationGeneration === generation) {
        if (updatingDrive) throw error
        current.publicationNotice = `Proyectado calculó las sugerencias, pero no pudo publicarlas en Dashboard: ${error instanceof Error ? error.message : 'error de publicación'}`
      }
    }
  } catch (error) {
    if (state === current && current.calculationGeneration === generation) current.error =
      (updatingDrive ? 'Se conserva la revisión anterior. ' : '') + (error instanceof Error ? error.message : 'No se pudo calcular Proyectado.')
  } finally {
    if (candidate && current.preview !== candidate) releaseCandidate(current.accessToken, candidate)
    if (replacement) releaseCandidate(current.accessToken, replacement)
    if (proposed) void deleteResult(proposed.result_id, current.accessToken)
    if (state === current) {
      current.busy = false
      render(container)
      if (current.calculation && current.calculationGeneration === generation) void loadResultPage(container, 1)
    }
  }
}

function loadResultPage(container, page = state.page, { preserveSearchFocus = false, filters = state.filters } = {}) {
  const current = state
  const resultId = current.calculation?.result_id
  if (!resultId) return
  const search = preserveSearchFocus ? container.querySelector('[name="projected-search"]') : null
  const cursor = search?.selectionStart ?? null
  current.queryController?.abort()
  window.clearTimeout(current.queryTimer)
  current.page = page
  current.query = null
  current.tableBusy = true
  current.tableError = ''
  const controller = new AbortController()
  current.queryController = controller
  render(container)
  if (search) {
    const updated = container.querySelector('[name="projected-search"]')
    updated?.focus()
    if (cursor !== null) {
      try { updated?.setSelectionRange(cursor, cursor) } catch { /* Input search puede no exponer selección. */ }
    }
  }
  current.queryTimer = window.setTimeout(async () => {
    try {
      const query = await requestApi(`/api/v1/projected/results/${encodeURIComponent(resultId)}/query`, {
        method: 'POST', token: current.accessToken, signal: controller.signal,
        body: {
          search: current.search, order: current.order, descending: current.descending,
          only_purchase: current.onlyPurchase,
          marca: filters.marca,
          categoria_abc: filters.categoria_abc,
          familia: filters.familia,
          page: current.page,
          page_size: current.pageSize,
        },
      })
      if (state !== current || controller.signal.aborted) return
      current.filterOptions = query.filter_options ?? current.filterOptions
      if (query.total_pages && query.total_pages < current.page) {
        loadResultPage(container, query.total_pages)
        return
      }
      current.calculation.version = query.version ?? current.calculation.version ?? 0
      current.query = query
      current.tableError = ''
    } catch (error) {
      if (state === current && !controller.signal.aborted) current.tableError = error instanceof Error ? error.message : 'No se pudo consultar el resultado.'
    } finally {
      if (state === current && !controller.signal.aborted) {
        current.tableBusy = false
        render(container)
      }
    }
  }, current.search ? 250 : 0)
}

async function exportResult(container, format) {
  const current = state
  const resultId = current.calculation?.result_id
  if (!resultId || !current.accessToken || current.exportBusy) return
  current.exportBusy = format
  current.exportError = ''
  render(container)
  try {
    await downloadFile(`/api/v1/projected/results/${encodeURIComponent(resultId)}/export`, {
      method: 'POST', token: current.accessToken,
      // La exportación incluye el resultado completo, independientemente de la página y los filtros visibles.
      body: { format, expected_version: current.calculation.version ?? 0, search: '', only_purchase: false, marca: '', categoria_abc: '', familia: '' },
      filename: `arex_proyectado.${format}`,
      revokeDelay: format === 'xlsx' ? 60_000 : 1000,
    })
  } catch (error) {
    if (state === current) current.exportError = error instanceof Error ? error.message : 'No se pudo descargar el archivo.'
  } finally {
    if (state === current) {
      current.exportBusy = ''
      render(container)
    }
  }
}

function renderConnectionFields(container) {
  const current = state
  const wrapper = element('div', 'projected-native-fields')
  if (current.sourceType === 'published_model') {
    const search = textInput({ name: 'model-search', value: current.modelSearch ?? '', type: 'search' })
    search.onchange = () => {
      current.modelSearch = search.value
      void loadPublishedModels(container)
    }
    wrapper.append(field('Buscar modelo', search, 'native-field'))
    if (current.modelOffset > 0) wrapper.append(button('Modelos anteriores', 'data-native-button', () => loadPublishedModels(container, current.modelOffset - 100)))
    if (current.modelOffset + 100 < current.modelTotal) wrapper.append(button('Más modelos', 'data-native-button', () => loadPublishedModels(container, current.modelOffset + 100)))
    const models = selectInput('published-model', [
      { value: '', label: 'Selecciona un modelo publicado' },
      ...current.publishedModels.map((item) => ({
        value: item.model_id,
        label: `${item.name} · ${item.category || 'General'} · v${item.current_version}`,
      })),
    ], current.publishedModelId)
    models.addEventListener('change', () => { void loadPublishedSelection(container, models.value) })
    wrapper.append(field('Modelo empresarial', models, 'native-field'))
    if (current.publishedContext) {
      const version = selectInput('published-model-version', current.publishedVersions.map((item) => ({
        value: String(item.version),
        label: `Versión ${item.version} · ${item.published_at ? new Date(item.published_at).toLocaleDateString('es') : 'fecha no disponible'}`,
      })), current.publishedVersion)
      version.addEventListener('change', () => { void loadPublishedSelection(container, current.publishedModelId, version.value) })
      wrapper.append(field('Versión inmutable', version, 'native-field'))
      const sources = current.publishedContext.sources ?? []
      const source = selectInput('published-model-source', [
        { value: '', label: 'Selecciona una fuente publicada' },
        ...sources.map((item) => ({
          value: item.source_id,
          label: `${item.logical_name || 'Fuente'} · ${Number(item.rows ?? 0).toLocaleString('es')} filas · ${item.availability === 'available' ? 'disponible' : 'supera límites'}`,
        })),
      ], current.publishedSourceId)
      source.addEventListener('change', () => { void loadPublishedSource(container, source.value) })
      wrapper.append(field('Fuente o dataset derivado', source, 'native-field'))
      const model = current.publishedContext.model
      wrapper.append(element('div', 'projected-native-source-info',
        `${model.name} · versión ${model.version} · publicado ${model.published_at ? new Date(model.published_at).toLocaleString('es') : 'sin fecha'} · SHA-256 ${String(model.snapshot_sha256 ?? '').slice(0, 12)}…`))
      wrapper.append(feedback('info', `Fuentes: ${sources.length} · dimensiones: ${current.publishedContext.dimensions?.length ?? 0} · medidas: ${current.publishedContext.measures?.length ?? 0}. La fuente se consulta en solo lectura; el resultado de Proyectado es independiente.`))
      const warnings = current.publishedContext.quality?.warnings ?? current.publishedContext.quality?.quality?.warnings ?? []
      if (warnings.length) wrapper.append(feedback('info', `La publicación contiene ${warnings.length} advertencias de calidad; revisa la definición y procedencia antes de planificar.`))
      if (!model.is_latest) wrapper.append(feedback('info', `Hay una versión más reciente publicada. Esta planificación permanece fijada a la versión ${model.version}; cambia de versión explícitamente para actualizarla.`))
      wrapper.append(planControls(current))
      if (current.publishedSource) {
        const forecast = element('div')
        const showRuns = async (offset = 0) => {
          try {
            const path = '/api/v1/dashboard/forecast/predictive/runs?model_id=' + current.publishedModelId + '&version=' + current.publishedVersion + '&offset=' + offset
            const rows = await requestApi(path, { token: current.accessToken, companyId: current.companyId || null })
            if (!forecast.isConnected || current !== state) return
            const picker = selectInput('purchase-forecast', [{ value: '', label: 'Demanda de la fuente' },
              ...rows.filter(r => r.status === 'ready' && r.config.level === 'codigo').map(r => ({
                value:r.run_id, label:[r.config.cutoff, r.config.days + ' días', r.config.frequency, r.config.unit, r.count + ' artículos', r.run_id.slice(0,8)].join(' · '),
              }))], current.config.forecast_id ?? '')
            picker.onchange = () => updateConfig(container, 'forecast_id', picker.value || null)
            forecast.replaceChildren(field('Demanda de planificación', picker))
            if (offset) forecast.append(button('Anterior', 'data-native-button', () => showRuns(offset - 25)))
            if (rows.length === 25) forecast.append(button('Más', 'data-native-button', () => showRuns(offset + 25)))
          } catch (error) { forecast.replaceChildren(feedback('error', error.message)) }
        }
        forecast.append(button('Elegir pronóstico de esta versión', 'data-native-button data-native-button--outline', () => showRuns()))
        wrapper.append(forecast)
        if (current.config.forecast_id) wrapper.append(feedback('info','Demanda predictiva · ' + current.config.forecast_id),
          button('Volver a demanda histórica','data-native-button',()=>updateConfig(container,'forecast_id',null)))
        wrapper.append(feedControls(current, (key, value) => updateConfig(container, key, value)))
        wrapper.append(element('div', 'projected-native-source-info', `${current.publishedSource.rows.toLocaleString('es')} filas · ${current.publishedSource.columns.length.toLocaleString('es')} columnas · ${current.publishedSource.artifact_format || 'snapshot'} · datos autorizados bajo demanda`))
        wrapper.append(button(current.publishedLoading ? 'Cargando vista previa…' : 'Vista previa (20 filas)', 'data-native-button data-native-button--outline', () => { void previewPublishedSource(container) }, { disabled: current.publishedLoading }))
        if (current.publishedPreview) wrapper.append(renderPublishedPreview(current.publishedPreview))
      }
    }
    if (current.publishedLoading) wrapper.append(feedback('info', 'Cargando catálogo y versión…'))
    if (current.sourceError) wrapper.append(feedback('error', current.sourceError))
    return wrapper
  }
  if (current.sourceType === 'dataset') {
    const activeSource = getActiveDataset()
    if (current.hydrating) {
      wrapper.append(feedback('info', 'Recuperando la fuente temporal de Datos Lineal…'))
    } else if (current.preview && activeSource?.dataset_id === current.preview.dataset_id) {
      wrapper.append(element('div', 'projected-native-source-info', `${current.preview.filename}${current.preview.selected_sheet ? ` · Hoja ${current.preview.selected_sheet}` : ''} · ${current.preview.rows.toLocaleString('es')} filas · ${current.preview.columns.length.toLocaleString('es')} columnas`))
      wrapper.append(feedback('info', 'Se utilizará la misma fuente importada en Datos Lineal; no es necesario volver a cargar el archivo.'))
      wrapper.append(button('Cambiar fuente en Datos Lineal', 'data-native-button data-native-button--outline', () => navigate('datos-lineal')))
    } else {
      wrapper.append(feedback('info', 'Para usar un archivo, impórtalo en Datos Lineal y pulsa “Enviar a Proyectado”.'))
      wrapper.append(button('Abrir Datos Lineal', 'data-native-button data-native-button--outline', () => navigate('datos-lineal')))
    }
    if (current.sourceError) wrapper.append(feedback('error', current.sourceError))
    return wrapper
  }

  if (current.connections.length) {
    const connection = selectInput('connection', current.connections.map((item) => ({ value: item.connection_id, label: item.label })), current.connectionId, { placeholder: 'Selecciona conexión' })
    connection.addEventListener('change', () => {
      state.connectionId = connection.value
      state.schema = ''
      state.table = ''
      state.inspection = null
      state.mapping = {}
      invalidateSource()
      render(container)
      if (state.connectionId) void loadCatalog(container)
    })
    wrapper.append(field('Conexión activa', connection, 'native-field'))
    if (current.catalog?.schemas.length) {
      const schema = selectInput('schema', [{ value: '', label: 'Esquema predeterminado' }, ...current.catalog.schemas.map((name) => ({ value: name, label: name }))], current.schema)
      schema.addEventListener('change', () => {
        state.schema = schema.value
        state.table = ''
        state.inspection = null
        state.mapping = {}
        invalidateSource()
        void loadCatalog(container)
      })
      wrapper.append(field('Esquema', schema, 'native-field'))
    }
    const table = selectInput('table', (current.catalog?.tables ?? []).map((item) => ({ value: item.name, label: `${item.name}${item.kind === 'view' ? ' · vista' : ''}` })), current.table, { placeholder: 'Selecciona tabla' })
    table.addEventListener('change', () => {
      state.table = table.value
      state.inspection = null
      state.mapping = {}
      invalidateSource()
      if (state.table) {
        const active = state
        void inspectTable(active, active.table).then(() => { if (state === active) render(container) }).catch((error) => {
          if (state === active) { active.sourceError = error instanceof Error ? error.message : 'No se pudieron consultar las columnas SQL.'; render(container) }
        })
      } else render(container)
    })
    wrapper.append(field('Tabla o vista', table, 'native-field'))
    if (current.table && !current.inspection && !current.sourceError) wrapper.append(element('p', 'data-native-privacy', 'Consultando columnas disponibles…'))
    if (current.sourceError) wrapper.append(feedback('error', current.sourceError))
  } else {
    const empty = element('div', 'related-native-empty')
    empty.append(element('span', '', 'Abre primero una conexión SQL en '))
    const link = element('a', '', 'Configuraciones')
    link.href = '#/configuraciones'
    empty.append(link)
    wrapper.append(empty)
  }
  return wrapper
}

function renderMapping(container, availableColumns) {
  const mapping = element('section', 'projected-native-mapping')
  mapping.append(element('span', 'data-native-kicker', 'ASIGNACIÓN DE COLUMNAS'), element('h2', '', 'Verifica los campos detectados'))
  if (!availableColumns.length) {
    mapping.append(element('p', 'data-native-privacy', 'Procesa un archivo o elige una tabla para asignar sus columnas.'))
    return mapping
  }
  const grid = element('div', 'projected-native-mapping-grid')
  if (state.sourceType === 'published_model' && state.mappingSuggestions) {
    const apply = button('Aplicar sugerencias con evidencia', 'data-native-button data-native-button--outline', () => {
      const proposals = []
      for (const [role, candidates] of Object.entries(state.mappingSuggestions.suggestions ?? {})) {
        const candidate = candidates.find((item) => item.recommended && item.score >= 0.75)
        if (candidate) proposals.push({ role, column: candidate.column, score: candidate.score })
      }
      proposals.sort((left, right) => right.score - left.score || left.role.localeCompare(right.role))
      const used = new Set()
      const mapping = {}
      for (const proposal of proposals) {
        if (used.has(proposal.column)) continue
        mapping[proposal.role] = proposal.column
        used.add(proposal.column)
      }
      state.mapping = mapping
      invalidateSource()
      render(container)
      void persistSettings(state)
    })
    grid.append(apply)
    mapping.append(feedback('info', 'Las sugerencias se basan en nombres, tipos y catálogo semántico; la puntuación no es una probabilidad y no se aplican hasta que confirmes el botón.'))
  }
  const roles = state.sourceType === 'published_model' ? [...mappingFields.filter(([key]) => key !== 'similar'), ...publishedFields] : mappingFields
  for (const [role, label] of roles) {
    const assignedElsewhere = new Set(Object.entries(state.mapping)
      .filter(([assignedRole, column]) => assignedRole !== role && column)
      .map(([, column]) => column))
    const options = availableColumns.filter((column) => !assignedElsewhere.has(column) || column === state.mapping[role])
    const select = selectInput(role, [{ value: '', label: 'Sin asignar' }, ...options.map((column) => ({ value: column, label: column }))], state.mapping[role] ?? '')
    select.addEventListener('change', () => {
      state.mapping = { ...state.mapping, [role]: select.value || null }
      invalidateSource()
      render(container)
      void persistSettings(state)
    })
    const fieldWrapper = field(label, select, 'native-field')
    const evidence = state.mappingSuggestions?.suggestions?.[role]?.slice(0, 2) ?? []
    if (evidence.length) {
      fieldWrapper.append(element('small', 'projected-native-mapping-evidence', `Sugerencias: ${evidence.map((item) => `${item.column} (${item.score.toFixed(2)}; ${item.evidence.join(' ')})`).join(' · ')}`))
    }
    grid.append(fieldWrapper)
  }
  mapping.append(grid, element('p', 'data-native-privacy', state.sourceType === 'published_model'
    ? 'El código, las ventas y las existencias deben mapearse explícitamente. Las identidades MDM no aprobadas no se tratan como coincidencias.'
    : 'Las columnas M.12…M.1 se detectan automáticamente; puedes fijar los extremos del histórico en los parámetros.'))
  return mapping
}

function renderPublishedPreview(preview) {
  const section = element('section', 'projected-native-published-preview')
  section.append(element('h3', '', 'Vista previa publicada · solo lectura'))
  const table = document.createElement('table')
  const head = document.createElement('thead')
  const header = document.createElement('tr')
  for (const column of preview.source.columns.slice(0, 30)) header.append(element('th', '', column))
  head.append(header)
  const body = document.createElement('tbody')
  for (const row of preview.records) {
    const tr = document.createElement('tr')
    for (const column of preview.source.columns.slice(0, 30)) tr.append(element('td', '', row[column] == null ? '—' : String(row[column])))
    body.append(tr)
  }
  table.append(head, body)
  section.append(table)
  return section
}

function renderConfig(container, availableColumns) {
  const config = state.config
  const details = element('details', 'projected-native-details')
  details.open = state.configExpanded
  details.addEventListener('toggle', () => { state.configExpanded = details.open })
  details.append(element('summary', '', 'Parámetros de cálculo · valores predeterminados AREX'))
  const grid = element('div', 'projected-native-config-grid')
  const configSelect = (label, key, values) => {
    const control = selectInput(key, values.map((value) => ({ value: String(value), label: `${value}${key === 'hist' ? ' meses' : ''}` })), String(config[key]))
    control.addEventListener('change', () => updateConfig(container, key, key === 'hist' ? Number(control.value) : control.value))
    grid.append(field(label, control, 'native-field'))
  }
  configSelect('Meses de histórico', 'hist', [3, 6, 12, 18, 24])
  if (state.sourceType === 'published_model') {
    const factor = textInput({ name: 'factor_demanda', value: String(config.factor_demanda ?? 1), type: 'number' })
    factor.step = '0.01'
    factor.min = '0.01'
    factor.max = '100'
    factor.onchange = () => updateConfig(container, 'factor_demanda', Number(factor.value))
    grid.append(field('Factor de demanda · 1 conserva la base', factor, 'native-field'))
    const snapshotPolicy = selectInput('snapshot-policy', [
      { value: 'as_published', label: 'No seleccionar snapshots (no válido para inventario histórico)' },
      { value: 'latest_per_item', label: 'Último snapshot por artículo' },
      { value: 'latest_per_item_warehouse', label: 'Último snapshot por artículo y almacén' },
      { value: 'exact_cutoff', label: 'Snapshot en la fecha exacta de corte' },
    ], config.politica_snapshot)
    snapshotPolicy.addEventListener('change', () => updateConfig(container, 'politica_snapshot', snapshotPolicy.value))
    grid.append(field('Política temporal de inventario', snapshotPolicy, 'native-field'))
    const cutoff = textInput({ name: 'fecha_corte', value: config.fecha_corte ?? '', type: 'date' })
    cutoff.addEventListener('change', () => updateConfig(container, 'fecha_corte', cutoff.value || null))
    grid.append(field('Fecha de corte', cutoff, 'native-field'))
  }
  const salesColumns = (label, key) => {
    const otherKey = key === 'ventas_ultimo' ? 'ventas_actual' : 'ventas_ultimo'
    const values = availableColumns.filter((column) => column !== config[otherKey])
    const control = selectInput(key, [{ value: '', label: 'Detección automática' }, ...values.map((column) => ({ value: column, label: column }))], config[key] ?? '')
    control.addEventListener('change', () => updateConfig(container, key, control.value || null))
    grid.append(field(label, control, 'native-field'))
  }
  salesColumns('Último mes del histórico (M.12)', 'ventas_ultimo')
  salesColumns('Mes actual (M.1)', 'ventas_actual')
  const numberConfig = (label, key, min, max) => {
    const control = textInput({ name: key, value: config[key], type: 'number', min, max })
    control.addEventListener('change', () => updateConfig(container, key, Number(control.value)))
    grid.append(field(label, control, 'native-field'))
  }
  numberConfig('Lead time predeterminado (días)', 'leadtime', 0, 365)
  numberConfig('Factor de seguridad (%)', 'seguridad', 0, 100)
  numberConfig('Nivel de servicio (%)', 'servicio', 80, 99)
  numberConfig('Efectividad mínima (%)', 'efectividad_min', 0, 100)
  numberConfig('Mínimo global de pedido', 'min_pedido', 0, 1000000000)
  numberConfig('Múltiplo global de compra', 'multiplo', 1, 1000000000)
  const abcBase = selectInput('abc-base', ['Unidades vendidas', 'Rentabilidad'].map((value) => ({ value, label: value })), config.abc_base)
  abcBase.addEventListener('change', () => updateConfig(container, 'abc_base', abcBase.value))
  grid.append(field('Base ABC', abcBase, 'native-field'))
  const abcOrigin = selectInput('abc-origin', ['Calculada por Arex', 'Sistema'].map((value) => ({ value, label: value })), config.abc_origen)
  abcOrigin.addEventListener('change', () => updateConfig(container, 'abc_origen', abcOrigin.value))
  grid.append(field('Origen de categoría ABC', abcOrigin, 'native-field'))
  details.append(grid)
  const flags = element('div', 'projected-native-checks')
  for (const [name, label] of [
    ['agrupar', 'Agrupar códigos repetidos'],
    ...(state.sourceType === 'published_model' ? [] : [['consolidar_equivalentes', 'Consolidar equivalencias']]),
    ['usar_efectividad', 'Evaluar efectividad de ventas'],
    ['usar_pendiente', 'Considerar pendiente de despacho'],
    ['transito_en_stock', 'Considerar tránsito como stock'],
    ['usar_abc', 'Calcular categoría ABC'],
    ['usar_maximo', 'Considerar stock máximo'],
    ...(state.sourceType === 'published_model' ? [
      ['confirmar_granularidad_aditiva', 'Confirmo que las filas repetidas por artículo representan cantidades aditivas'],
      ['aceptar_ventas_nulas_como_cero', 'Confirmo que ventas históricas vacías significan cero ventas'],
      ['aceptar_stock_nulo_como_cero', 'Confirmo que existencias vacías significan cero stock'],
    ] : []),
  ]) {
    const checkbox = document.createElement('input')
    checkbox.type = 'checkbox'
    checkbox.checked = Boolean(config[name])
    checkbox.addEventListener('change', () => updateConfig(container, name, checkbox.checked))
    const wrapper = element('label', '')
    wrapper.append(checkbox, element('span', '', label))
    flags.append(wrapper)
  }
  details.append(flags)
  return details
}

function linealPicker(current) {
  const box = element('div', 'projected-native-exports')
  const options = element('div')
  const status = element('small', '', current.lineal ? current.lineal.filename : 'Origen del cálculo')
  const load = button('Datos Lineal · Elegir fuente para AREX', 'data-native-button data-native-button--outline', async () => {
    load.disabled = true
    try {
      const { sources } = await requestApi('/api/v1/data/sources', { token: current.accessToken })
      if (state !== current || !box.isConnected) return
      const candidates = sources.filter(item => !item.published && Number.isInteger(item.version))
      const picker = selectInput('arex-lineal-source', [
        { value: '', label: 'Usar origen del cálculo' },
        ...candidates.map((item, index) => ({ value: item.dataset_id,
          label: (index + 1) + ' · ' + item.filename + ' · versión ' + item.version })),
      ], current.lineal?.dataset_id)
      picker.setAttribute('aria-label', 'Fuente de Datos Lineal para incorporar artículos')
      picker.addEventListener('change', () => {
        current.lineal = candidates.find(item => item.dataset_id === picker.value) ?? null
        status.textContent = current.lineal?.filename ?? 'Origen del cálculo'
      })
      options.replaceChildren(picker)
      status.textContent = candidates.length ? 'Solo lectura · se conserva el cálculo actual.' : 'Sin fuentes disponibles.'
    } catch (error) { status.textContent = error.message }
    finally { load.disabled = false }
  })
  const file = document.createElement('input')
  file.type = 'file'
  file.hidden = true
  file.accept = '.xlsx,.xls,.csv'
  const upload = button('Cargar fuente adicional', 'data-native-button data-native-button--outline', () => file.click())
  file.addEventListener('change', async () => {
    const source = file.files?.[0]
    if (!source || !current.calculation) return
    const resultId = current.calculation.result_id
    const company = getActiveCompanyId()
    upload.disabled = load.disabled = true
    status.textContent = 'Leyendo Datos Lineal…'
    try {
      const result = await uploadFile('/api/v1/data/preview', source, {
        company_id: company, keep_result_id: resultId, import_id: crypto.randomUUID(),
      }, current.accessToken)
      if (state !== current || current.calculation?.result_id !== resultId || getActiveCompanyId() !== company) return
      current.lineal = { dataset_id: result.dataset_id, filename: result.filename, version: result.version }
      options.replaceChildren()
      status.textContent = result.filename + ' · ' + result.rows + ' filas · Lista para incorporar con AREX'
    } catch (error) { status.textContent = error.message }
    finally {
      file.value = ''
      upload.disabled = load.disabled = false
    }
  })
  box.append(load, upload, file, options, status)
  return box
}

function renderResults(container) {
  const calculation = state.calculation
  if (!calculation) {
    const empty = element('section', 'data-native-empty')
    empty.append(element('span', 'data-native-empty-icon', '⌁'), element('h2', '', 'Proyección pendiente'), element('p', '', 'Envía una fuente desde Datos Lineal o selecciona una conexión SQL, verifica los campos y ejecuta el cálculo real.'))
    container.append(empty)
    return
  }
  const results = element('section', 'projected-native-results')
  const heading = element('div', 'data-native-preview-heading')
  heading.append(element('div'))
  heading.firstChild.append(element('span', 'data-native-kicker', `RESULTADO REAL · ${calculation.source}`), element('h2', '', 'Planificación de compra'), element('p', '', `${Number(calculation.source_rows ?? 0).toLocaleString('es')} filas consultadas · ${calculation.source_type === 'sql' ? 'conexión SQL de solo lectura' : calculation.source_type === 'published_model' ? 'modelo publicado de solo lectura' : 'fuente temporal de Datos Lineal'}.`))
  heading.append(element('span', 'projected-native-count', `${calculation.summary.items_analyzed.toLocaleString('es')} artículos`))
  results.append(heading)
  saveControls(results, state.accessToken, null, calculation)
  if (calculation.model) {
    results.append(planControls(state, true))
    if (calculation.forecast) results.append(feedback('info', 'Pronóstico ' + calculation.forecast.run_id +
      ' · ' + calculation.forecast.days + ' días · factor ' + calculation.forecast.factor))
    results.append(feedback('info', `Modelo ${calculation.model.name} · v${calculation.model.version} · publicación ${String(calculation.model.snapshot_sha256 ?? '').slice(0, 12)}… · fuente ${String(calculation.model.source_sha256 ?? '').slice(0, 12)}…. El resultado no modifica la publicación.`))
    const diagnostics = calculation.planning_diagnostics ?? {}
    const diagnosticEntries = [
      ['Códigos repetidos', diagnostics.duplicate_item_code_rows],
      ['Sin código', diagnostics.rows_without_item_code],
      ['Sin existencias', diagnostics.rows_without_stock],
      ['Sin costo', diagnostics.rows_without_cost],
      ['Identidad ambigua', diagnostics.ambiguous_identity_rows],
      ['Sin historial informado', diagnostics.rows_without_sales_history],
    ].filter(([, value]) => value !== null && value !== undefined)
    if (diagnosticEntries.length) {
      const report = element('div', 'projected-native-model-diagnostics')
      report.append(element('h3', '', 'Diagnóstico de abastecimiento'))
      for (const [label, value] of diagnosticEntries) report.append(element('span', '', `${label}: ${Number(value).toLocaleString('es')}`))
      results.append(report)
    }
  }
  if (state.publicationNotice) results.append(feedback('info', state.publicationNotice))
  if (calculation.persistence_warning) results.append(feedback('info', `El cálculo se completó, pero no se pudo guardar su trazabilidad: ${calculation.persistence_warning}`))
  if (calculation.more_rows_available || calculation.warnings.length) {
    const warnings = element('div', 'projected-native-warnings')
    for (const warning of calculation.warnings) warnings.append(feedback('info', warning))
    if (calculation.more_rows_available) warnings.append(feedback('info', 'Esta proyección es una muestra limitada; amplía la consulta desde la fuente para analizar todos los registros.'))
    results.append(warnings)
  }
  const kpis = element('div', 'projected-native-kpis')
  for (const [label, value, note, tone, icon] of [
    ['Artículos analizados', calculation.summary.items_analyzed, 'Después de las reglas de agrupación', 'blue', '▦'],
    ['Artículos con sugerido', calculation.summary.items_to_buy, 'Unidades sugeridas > 0', 'green', '✓'],
    ['Unidades sugeridas', calculation.summary.suggested_units, 'Resultado del motor de compra', 'cyan', '↗'],
    ['Unidades finales', calculation.summary.final_units ?? calculation.summary.suggested_units, 'Incluye ajustes manuales y lotes', 'green', '✓'],
    ['Baja efectividad', calculation.summary.low_effectiveness, 'Inferior al umbral configurado', 'amber', '!'],
    ['Ventas en alza', calculation.summary.sales_up ?? 0, 'Tendencia positiva', 'green', '↗'],
    ['Ventas bajas', calculation.summary.sales_down ?? 0, 'Tendencia negativa o sin ventas recientes', 'rose', '↘'],
    ['Sin stock', calculation.summary.out_of_stock ?? 0, 'Stock considerado igual a cero', 'violet', 'Ø'],
  ]) {
    const card = element('article', `projected-native-kpi projected-native-kpi--${tone}`)
    const heading = element('div', 'projected-native-kpi-heading')
    heading.append(element('span', '', label), element('span', 'projected-native-kpi-icon', icon))
    heading.lastChild.setAttribute('aria-hidden', 'true')
    card.append(heading, element('strong', '', Number(value).toLocaleString('es', { maximumFractionDigits: 2 })), element('small', '', note))
    kpis.append(card)
  }
  results.append(kpis)

  const tableCard = element('section', 'data-native-card projected-native-table-card')
  const toolbar = element('div', 'projected-native-table-heading')
  toolbar.append(element('div'))
  toolbar.firstChild.append(element('h2', '', 'Detalle de artículos'), element('p', '', 'Filtra y pagina los resultados en el servidor.'))
  const exports = element('div', 'projected-native-exports')
  if (state.tableExpanded) {
    exports.append(button('Minimizar', 'data-native-button data-native-button--outline', () => setTableExpanded(container, false)))
  }
  exports.append(button(state.exportBusy === 'xlsx' ? 'Preparando…' : 'Excel', 'data-native-button data-native-button--outline', () => { void exportResult(container, 'xlsx') }, { disabled: Boolean(state.exportBusy) }))
  exports.append(button(state.exportBusy === 'csv' ? 'Preparando…' : 'CSV', 'data-native-button data-native-button--outline', () => { void exportResult(container, 'csv') }, { disabled: Boolean(state.exportBusy) }))
  toolbar.append(exports)
  tableCard.append(toolbar)
  if (state.query) {
    const current = state
    tableCard.append(detailActions(current, () => current === state), linealPicker(current))
  }

  const filters = element('div', 'projected-native-filters')
  const search = textInput({ name: 'projected-search', value: state.search, type: 'search', placeholder: 'Buscar código, descripción o valor…', maxLength: 200 })
  search.addEventListener('input', () => {
    state.search = search.value.slice(0, 200)
    state.page = 1
    loadResultPage(container, 1, { preserveSearchFocus: true })
  })
  const searchLabel = element('label', 'data-native-search')
  searchLabel.append(element('span', '', '⌕'), search)
  filters.append(searchLabel)
  const onlyPurchase = document.createElement('input')
  onlyPurchase.type = 'checkbox'
  onlyPurchase.checked = state.onlyPurchase
  onlyPurchase.addEventListener('change', () => {
    state.onlyPurchase = onlyPurchase.checked
    state.page = 1
    loadResultPage(container, 1)
  })
  const purchaseLabel = element('label', 'projected-native-checkbox')
  purchaseLabel.append(onlyPurchase, element('span', '', 'Solo artículos con sugerido'))
  filters.append(purchaseLabel)
  for (const [dimension, label, allLabel] of FILTER_DIMENSIONS) {
    const options = [...(state.filterOptions[dimension] ?? [])]
    const selected = state.filters[dimension]
    if (selected && !options.some((value) => value.trim().toLocaleLowerCase() === selected.trim().toLocaleLowerCase())) {
      options.unshift(selected)
    }
    const select = selectInput(
      `projected-filter-${dimension}`,
      [{ value: '', label: options.length ? allLabel : 'Sin datos disponibles' }, ...options.map((value) => ({ value, label: value }))],
      selected,
    )
    select.disabled = options.length === 0
    select.addEventListener('change', () => {
      const selectedFilters = { ...state.filters, [dimension]: select.value }
      state.filters = selectedFilters
      state.page = 1
      loadResultPage(container, 1, { filters: selectedFilters })
    })
    filters.append(field(label, select, 'native-field projected-native-filter-field'))
  }
  const pageSize = selectInput('page-size', [
    ...PAGE_SIZE_OPTIONS.map((value) => ({ value: String(value), label: String(value) })),
    { value: '0', label: 'Todas' },
  ], String(state.pageSize))
  pageSize.addEventListener('change', () => {
    state.pageSize = Number(pageSize.value)
    state.page = 1
    loadResultPage(container, 1)
  })
  const pageControls = element('div', 'projected-native-page-controls')
  pageControls.append(field('Filas', pageSize, 'native-field projected-native-page-size'))
  if (!state.tableExpanded) {
    pageControls.append(button('Ampliar', 'data-native-button data-native-button--outline projected-native-expand', () => setTableExpanded(container, true), { ariaLabel: 'Ampliar tabla a pantalla completa' }))
  }
  if (state.order) filters.append(button(state.order + (state.descending ? ' ↓ ×' : ' ↑ ×'), 'data-native-button', () => {
    state.order = null
    void loadResultPage(container, 1)
  }))
  filters.append(pageControls)
  tableCard.classList.toggle('projected-native-table-card--expanded', state.tableExpanded)
  tableCard.append(filters)
  if (state.exportError) tableCard.append(feedback('error', state.exportError))
  if (state.tableError) tableCard.append(feedback('error', state.tableError))
  if (state.tableBusy && !state.query) tableCard.append(feedback('info', 'Cargando filas…'))
  if (state.query) {
    const { columns, records, code_column: codeColumn, version } = state.query
    const table = dataTable(columns, records, { emptyText: 'No hay filas que coincidan con los filtros.' })
    if (calculation.model && codeColumn && records.length) {
      const editor = element('details', 'projected-native-mapping')
      editor.append(element('summary', '', 'Explicar o ajustar un artículo de esta página'))
      const item = selectInput('review-item', records.map((row, i) => ({ value: String(i), label: String(row[codeColumn]) })), '0')
      const quantity = textInput({ name: 'review-quantity', type: 'number', value: '' })
      const reason = textInput({ name: 'review-reason', value: '' })
      const explanation = element('p')
      const message = element('div')
      const show = () => {
        const row = records[Number(item.value)]
        const config = calculation.config
        explanation.textContent = [
          'Histórico solicitado ' + config.hist + ' meses', 'Seguridad ' + config.seguridad + '%',
          'Servicio ' + config.servicio + '%', 'Horizonte de reposición 30 días más plazo',
          'Mínimo global ' + config.min_pedido, 'Múltiplo global ' + config.multiplo,
          ...['Venta promedio mensual','Lead time (días)','Stock actual','Inventario comprometido','Stock en tránsito',
            'Compras abiertas','Pendiente de despacho','Stock mínimo','Disponibilidad proyectada','Necesidad antes de múltiplos',
            'Método predictivo','Pronóstico central','Demanda base antes del pronóstico','Demanda predictiva mensual','Demanda durante plazo','Seguridad porcentual (unidades)','Seguridad estadística (unidades)','Objetivo de inventario',
            'Mínimo proveedor origen','Múltiplo proveedor origen','Sugerido original','Sugerido de compra','Cantidad manual',
            'Cantidad ajustada','Motivo del ajuste','Comentario de Arex'].filter(k => row[k] != null).map(k => k + ' ' + row[k])
        ].join(' · ')
        quantity.value = ''
        reason.value = ''
      }
      item.onchange = show
      show()
      const current = state
      const submit = button('Confirmar ajuste', 'data-native-button', async () => {
        const code = records[Number(item.value)][codeColumn]
        if (!quantity.value || !reason.value.trim()) {
          message.replaceChildren(feedback('error', 'Indica la cantidad y el motivo.'))
          return
        }
        if (!window.confirm('¿Aplicar ' + quantity.value + ' a ' + code + ' respetando mínimos y múltiplos?')) return
        submit.disabled = true
        try {
          const revision = await requestApi('/api/v1/projected/results/' + calculation.result_id + '/adjust', {
            method: 'POST', token: current.accessToken, companyId: current.companyId || null,
            body: { code, quantity: Number(quantity.value), reason: reason.value, confirmed: true, revision: version },
          })
          if (state !== current || current.calculation !== calculation) return
          calculation.version = revision.version
          calculation.summary.final_units = revision.final_units
          current.publicationNotice = 'Cantidad ajustada ' + revision.adjusted + ' · Guarda la revisión para conservarla.' +
            (revision.publication_failed ? ' No se actualizó el Dashboard.' : '')
          loadResultPage(container)
        } catch (error) { message.replaceChildren(feedback('error', error.message)) }
        finally { submit.disabled = false }
      })
      editor.append(item, explanation, field('Cantidad manual', quantity, 'native-field'), field('Motivo', reason, 'native-field'), submit, message)
      tableCard.append(editor)
    }
    const selectionVersion = calculation.result_id + '/' + version
    if (state.selectionVersion !== selectionVersion) {
      state.selectedCodes.clear()
      state.selectionVersion = selectionVersion
    }
    const index = columns.indexOf(codeColumn)
    if (index >= 0 && version === (calculation.version ?? 0)) {
      const selected = state.selectedCodes
      const clear = button('', 'data-native-button', () => {
        selected.clear()
        render(container)
      })
      const updateCount = () => {
        clear.textContent = 'Selección AREX · ' + selected.size + '/30 · Limpiar'
        clear.disabled = selected.size === 0
      }
      updateCount()
      exports.prepend(clear)
      const rows = table.querySelectorAll('tbody tr')
      records.forEach((row, position) => {
        const code = String(row[codeColumn] ?? '')
        if (!code.trim() || code.length > 256) return
        const check = document.createElement('input')
        check.type = 'checkbox'
        check.checked = selected.has(code)
        check.setAttribute('aria-label', 'Seleccionar artículo ' + code)
        check.addEventListener('change', () => {
          if (check.checked && selected.size >= 30) check.checked = false
          if (check.checked) selected.add(code)
          else selected.delete(code)
          updateCount()
        })
        rows[position].cells[index].prepend(check)
      })
    }
    tableCard.append(table)
  }
  const pager = element('div', 'data-native-pagination')
  if (state.query) {
    const first = state.query.total_rows ? (state.query.page - 1) * state.query.page_size + 1 : 0
    const last = Math.min(state.query.page * state.query.page_size, state.query.total_rows)
    pager.append(element('span', 'projected-native-page-summary', `Mostrando ${first.toLocaleString('es')}–${last.toLocaleString('es')} de ${state.query.total_rows.toLocaleString('es')} artículos`))
  } else pager.append(element('span', 'projected-native-page-summary', 'Consultando resultado…'))
  const controls = element('div', 'data-native-pagination-controls')
  controls.append(button('‹', 'data-native-page-button', () => loadResultPage(container, Math.max(1, state.page - 1)), { disabled: !state.query || state.page <= 1 || state.tableBusy, ariaLabel: 'Página anterior' }))
  controls.append(element('span', '', state.query ? `${state.query.total_pages ? state.page : 0} / ${state.query.total_pages}` : '—'))
  controls.append(button('›', 'data-native-page-button', () => loadResultPage(container, state.page + 1), { disabled: !state.query || state.page >= state.query.total_pages || state.tableBusy, ariaLabel: 'Página siguiente' }))
  pager.append(controls)
  tableCard.append(pager)
  results.append(tableCard)
  container.append(results)
}

function render(container) {
  container.replaceChildren()
  const header = element('header', 'data-native-heading')
  header.append(element('p', 'data-native-eyebrow', 'AREX 2.0 · PLANIFICACIÓN DE COMPRAS'), element('h1', '', 'Proyectado'), element('p', '', 'Calcula sugerencias de compra con el motor analítico Python y tus datos reales.'))
  container.append(header)
  if (!state.busy && !state.hydrating) {
    const openSource = copy => {
      invalidateSource(state)
      void loadActiveDataset(container, copy)
    }
    spacePicker(container, state.accessToken, 'Proyectado', openSource)
    drivePanel(container, state.accessToken, 'Proyectado', openSource)
    if (state.sourceType === 'dataset' && state.preview?.provenance?.drive) {
      container.append(feedback('info', driveInfo(state.preview)))
      if (state.preview.provenance.drive.id) container.append(button('Actualizar datos',
        'data-native-button data-native-button--outline', event => calculate(container, event, true)))
    }
  }
  const card = element('section', 'data-native-card projected-native-source')
  const toggles = element('div', 'live-native-source-toggle')
  toggles.append(button('Importar nuevo archivo', 'live-native-tab', () => navigate('datos-lineal')))
  toggles.append(button(getActiveDataset() ? 'Reutilizar fuente de Datos Lineal' : 'Fuente Datos Lineal', `live-native-tab${state.sourceType === 'dataset' ? ' live-native-tab--active' : ''}`, () => changeSource(container, 'dataset')))
  toggles.append(button('Modelo publicado', `live-native-tab${state.sourceType === 'published_model' ? ' live-native-tab--active' : ''}`, () => changeSource(container, 'published_model')))
  toggles.append(button('Conexión SQL', `live-native-tab${state.sourceType === 'sql' ? ' live-native-tab--active' : ''}`, () => changeSource(container, 'sql')))
  card.append(toggles, renderConnectionFields(container))
  const availableColumns = state.sourceType === 'dataset'
    ? (state.preview?.dataset_id && state.sheet === (state.preview.selected_sheet ?? '') && state.headerRow === state.preview.header_row ? state.preview.columns : [])
    : state.sourceType === 'published_model'
      ? (state.publishedSource?.columns ?? [])
      : (state.inspection?.columns ?? [])
  card.append(renderMapping(container, availableColumns), renderConfig(container, availableColumns))
  const form = document.createElement('form')
  const footer = element('div', 'projected-native-form-footer')
  footer.append(element('p', '', 'El cálculo utiliza el motor existente de Proyectado y no modifica la fuente ni los modelos publicados.'), button(state.busy ? 'Validando y calculando…' : 'Calcular sugeridos', 'data-native-button', null, { type: 'submit', disabled: state.busy || state.hydrating || (state.sourceType === 'dataset' ? !state.preview?.dataset_id : state.sourceType === 'published_model' ? !state.publishedSource : !state.inspection) }))
  form.append(footer)
  form.addEventListener('submit', (event) => { void calculate(container, event) })
  card.append(form)
  if (state.validation?.warnings?.length) {
    const diagnostics = element('div', 'projected-native-model-diagnostics')
    diagnostics.append(element('h3', '', 'Advertencias y validaciones'))
    for (const warning of state.validation.warnings) diagnostics.append(feedback(state.validation.valid ? 'info' : 'error', warning))
    card.append(diagnostics)
  }
  if (state.error) card.append(feedback('error', state.error))
  container.append(card)
  renderResults(container)
}

export function renderProjected(container, accessToken) {
  bindAgent('proyectado', () => ({ source: state.sourceType === 'sql' ? null : undefined, result_id: state.calculation?.result_id, result_version: state.calculation?.version ?? 0, mapping: state.mapping,
    lineal_id: state.lineal?.dataset_id, lineal_version: state.lineal?.version,
    selected: state.selectionVersion === state.calculation?.result_id + '/' + (state.calculation?.version ?? 0)
      ? [...state.selectedCodes] : [],
    projection_view: { ...state.filters, search: state.search, only_purchase: state.onlyPurchase,
      order: state.order, descending: state.descending } }), {
    'projection-filters': criteria => {
      state.filters = { marca: criteria.marca ?? '', familia: criteria.familia ?? '', categoria_abc: criteria.categoria_abc ?? '' }
      state.order = criteria.order ?? null
      state.descending = criteria.descending !== false
      state.search = criteria.search ?? ''
      state.onlyPurchase = criteria.only_purchase === true
      void loadResultPage(container, 1)
    },
    'projected-updated': result => {
      if (state.calculation?.result_id !== result.result_id) return
      if (result.summary) state.calculation.summary = result.summary
      state.calculation.version = result.version
      if (result.columns) state.calculation.columns = result.columns
      if (state.order && !result.columns?.includes(state.order)) state.order = null
      void loadResultPage(container, state.page)
      if (result.publication_failed) {
        state.publicationNotice = 'Cambios guardados. No se pudo actualizar la publicación del Dashboard.'
        render(container)
      }
    },
    'dataset-updated': result => {
      if (state.preview?.dataset_id === result.dataset_id) {
        invalidateSource(state)
        void loadActiveDataset(container, getActiveDataset())
      }
    }
  })
  if ((state.accessToken && state.accessToken !== accessToken) || state.companyId !== (getActiveCompanyId() ?? '')) {
    state.queryController?.abort()
    window.clearTimeout(state.queryTimer)
    closeExpandedTable()
    state = emptyState()
  }
  state.accessToken = accessToken
  state.companyId = state.companyId || getActiveCompanyId() || ''
  const activeSource = getActiveDataset()
  if (!activeSource && state.sourceType === 'dataset' && state.preview) {
    state.preview = null
    state.mapping = {}
    invalidateSource(state)
  }
  render(container)
  if (activeSource && state.sourceType === 'dataset' && state.preview?.dataset_id !== activeSource.dataset_id && !state.hydrating) {
    void loadActiveDataset(container, activeSource)
  }
  if (!state.initialized) {
    state.initialized = true
    void loadConnections(container)
  }
}

export function disposeProjected() {
  unbindAgent()
  const previous = state
  closeExpandedTable()
  previous.queryController?.abort()
  previous.catalogController?.abort()
  previous.inspectionController?.abort()
  window.clearTimeout(previous.queryTimer)
  state = emptyState()
  if (!previous.calculation || previous.calculation.result_id !== activeProjection()?.calculation.result_id) {
    void deleteResult(previous.calculation?.result_id, previous.accessToken)
  }
}
