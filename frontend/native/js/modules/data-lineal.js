import { saveControls, spacePicker } from './workspace.js'
import { driveInfo, drivePanel, refreshDrive, commitDrive, releaseCandidate } from './google-drive.js'
import { bindAgent, unbindAgent } from '../services/agent.js'
import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { clearActiveAnalysis, clearActiveDataset, getActiveDataset, getDatasetOwner, setActiveDataset } from '../services/active-dataset.js'
import { getActiveCompanyId } from '../services/active-company.js'
import { downloadFile, requestApi, uploadFile } from '../services/api-client.js'
import { navigate } from '../core/router.js'

const PAGE_SIZE = 25
const mappingFields = [
  ['codigo', 'Código'], ['descripcion', 'Descripción'], ['grupo', 'Grupo o familia'],
  ['procedencia', 'Procedencia del inventario'], ['tipo_proveedor', 'Tipo de proveedor'], ['pais', 'País'], ['proveedor', 'Proveedor'],
  ['moneda', 'Moneda'], ['leadtime', 'Lead time (días)'], ['costo', 'Costo unitario'],
  ['abc_sistema', 'Clasificación ABC'], ['stock', 'Stock actual'], ['transito', 'Stock en tránsito'],
  ['minimo', 'Stock mínimo'], ['maximo', 'Stock máximo'], ['fecha_venta', 'Fecha transaccional'],
  ['unidades_venta', 'Unidades vendidas'], ['tendencia', 'Tendencia calculada'],
  ['sugerido', 'Unidades sugeridas de compra'], ['ventas_ultimo', 'Inicio histórico (M.12)'],
  ['ventas_actual', 'Final histórico (M.1)'],
]
const projectedRoles = new Set([
  'codigo', 'descripcion', 'similar', 'stock', 'transito', 'compra', 'pendiente_despacho',
  'min_pedido_proveedor', 'multiplo_proveedor', 'minimo', 'maximo', 'leadtime', 'venta_prom',
  'prediccion', 'costo', 'precio_venta', 'abc_sistema', 'marca', 'numero_interno', 'fecha_llegada',
  'descripcion_en',
])

function projectedMapping(mapping) {
  return Object.fromEntries(Object.entries(mapping ?? {}).filter(([role]) => projectedRoles.has(role)))
}

function emptyState() {
  return {
    file: null,
    fileDatasetId: '',
    attempt: null,
    notice: '',
    accessToken: '',
    companyId: getActiveCompanyId(),
    owner: getDatasetOwner(),
    sources: null,
    dataset: null,
    pageData: null,
    search: '',
    page: 1,
    sheet: '',
    headerRow: 1,
    busy: false,
    tableBusy: false,
    exportBusy: false,
    hydrating: false,
    error: '',
    tableError: '',
    queryTimer: undefined,
    queryController: undefined,
    registryModels: [],
    registrySearch: '',
    registryStatus: 'published',
    registryOffset: 0,
    registryTotal: 0,
    registryModel: null,
    registryVersions: [],
    registryVersion: null,
    registrySources: [],
    registrySourceId: '',
    registryPreview: null,
    registryBusy: false,
    registryError: '',
  }
}

let state = emptyState()

function inScope(current) {
  return state === current && current.companyId === getActiveCompanyId() && current.owner === getDatasetOwner()
}

async function deleteDataset(datasetId, { accessToken: token, companyId }) {
  if (!token) throw new Error('Sesión no disponible.')
  const result = await requestApi(`/api/v1/data/${encodeURIComponent(datasetId)}`, {
    method: 'DELETE', token, companyId, headers: { Prefer: 'return=representation' },
  })
  if (result?.status === 'pending') return 'El servidor liberará la fuente al finalizar las operaciones activas.'
  if (result?.status === 'absent') return 'Esta fuente ya no está disponible en el contexto actual.'
  if (result?.status === 'deleted') return 'El servidor confirmó la eliminación de la fuente.'
  throw new Error('Respuesta de eliminación desconocida.')
}

function forgetSource(current, id) {
  clearActiveDataset(id)
  current.dataset = null
  current.pageData = null
  current.fileDatasetId = ''
  current.sources = null
}

function heading() {
  const header = element('header', 'data-native-heading')
  header.append(
    element('p', 'data-native-eyebrow', 'AREX 2.0 · EXPLORACIÓN DE FUENTES'),
    element('h1', '', 'Datos lineal'),
    element('p', '', 'Carga un archivo CSV o Excel, revisa una muestra real y consulta sus registros con búsqueda y paginación en el servidor.'),
  )
  return header
}

function startQuery(container, page = state.page, { preserveSearchFocus = false } = {}) {
  if (!state.dataset) return
  const searchInput = preserveSearchFocus ? container.querySelector('[name="search"]') : null
  const cursor = searchInput?.selectionStart ?? null
  state.queryController?.abort()
  window.clearTimeout(state.queryTimer)
  const current = state
  current.page = page
  current.pageData = null
  current.tableBusy = true
  current.tableError = ''
  render(container)
  if (searchInput) {
    const updatedSearch = container.querySelector('[name="search"]')
    updatedSearch?.focus()
    if (cursor !== null) {
      try { updatedSearch?.setSelectionRange(cursor, cursor) } catch { /* Algunos navegadores no exponen el cursor de input search. */ }
    }
  }
  const controller = new AbortController()
  current.queryController = controller
  const run = async () => {
    try {
      const result = await requestApi('/api/v1/data/query', {
        method: 'POST',
        token: current.accessToken,
        body: { dataset_id: current.dataset.dataset_id, search: current.search, page: current.page, page_size: PAGE_SIZE },
        signal: controller.signal,
      })
      if (!inScope(current) || controller.signal.aborted) return
      current.pageData = result
      current.tableError = ''
    } catch (error) {
      if (!inScope(current) || controller.signal.aborted) return
      if (error.status === 404) {
        forgetSource(current, current.dataset.dataset_id)
        current.error = error.message
      } else {
        current.tableError = error instanceof Error ? error.message : 'No se pudieron consultar los registros.'
      }
    } finally {
      if (inScope(current) && !controller.signal.aborted) {
        current.tableBusy = false
        render(container)
      }
    }
  }
  current.queryTimer = window.setTimeout(() => { void run() }, current.search ? 250 : 0)
}

async function submitFile(container, event) {
  event.preventDefault()
  const current = state
  current.error = ''
  if (!current.file) {
    current.error = 'Selecciona un archivo CSV o Excel para continuar.'
    render(container)
    return
  }
  if (current.file.size > 20 * 1024 * 1024) {
    current.error = 'El archivo supera el límite de 20 MB.'
    render(container)
    return
  }
  if (current.busy || current.hydrating || !inScope(current)) return
  current.notice = ''
  const previous = current.dataset?.dataset_id
  if (previous && current.fileDatasetId === previous && current.headerRow === current.dataset.header_row &&
      current.sheet === (current.dataset.selected_sheet ?? '')) {
    startQuery(container, 1)
    return
  }
  const settings = JSON.stringify([previous, current.headerRow, current.sheet])
  if (current.attempt?.settings !== settings) current.attempt = { settings, id: crypto.randomUUID() }
  current.queryController?.abort()
  window.clearTimeout(current.queryTimer)
  current.tableBusy = false
  current.busy = true
  current.sources = null
  render(container)
  try {
    const result = await uploadFile('/api/v1/data/preview', current.file, {
      company_id: current.companyId,
      import_id: current.attempt.id,
      replace_dataset_id: previous,
      header_row: current.headerRow,
      ...(current.sheet ? { sheet: current.sheet } : {}),
    }, current.accessToken)
    if (!inScope(current)) {
      // Use the original bearer and company even if the user switched contexts mid-upload.
      await deleteDataset(result.dataset_id, current)
      return
    }
    current.attempt = null
    current.dataset = { ...result, company_id: current.companyId }
    current.fileDatasetId = result.dataset_id
    setActiveDataset(current.dataset)
    current.sheet = result.selected_sheet ?? ''
    current.headerRow = result.header_row
    current.search = ''
    current.page = 1
    current.tableError = ''
    current.pageData = {
      records: result.preview.slice(0, PAGE_SIZE),
      total_rows: result.rows,
      page: 1,
      page_size: PAGE_SIZE,
      total_pages: Math.ceil(result.rows / PAGE_SIZE),
      search: '',
    }
    render(container)
    startQuery(container, 1)
  } catch (error) {
    if (!inScope(current)) {
      // La cancelación puede llegar después de que el servidor confirme la importación.
      if (current.attempt && current.companyId !== getActiveCompanyId() && current.owner === getDatasetOwner()) {
        try {
          const { sources } = await requestApi('/api/v1/data/sources', {
            token: current.accessToken, companyId: current.companyId,
          })
          const committed = sources.find(item => item.import_id === current.attempt.id)
          if (committed && committed.dataset_id !== previous) await deleteDataset(committed.dataset_id, current)
        } catch { /* La sesión temporal conserva su vencimiento si se perdió el acceso. */ }
      }
      return
    }
    current.error = error instanceof Error ? error.message : 'No se pudo procesar el archivo.'
    if (error.status === 404 && current.dataset) {
      forgetSource(current, current.dataset.dataset_id)
      current.attempt = null
      current.error += ' Pulsa Analizar archivo para repetir la carga.'
    }
  } finally {
    current.busy = false
    if (inScope(current)) render(container)
  }
}

async function clearFile(container, datasetId = state.dataset?.dataset_id) {
  const current = state
  if (current.busy || current.hydrating || !inScope(current)) return
  current.busy = true
  current.error = ''
  render(container)
  try {
    let targetId = datasetId
    // A lost response may have committed a replacement without delivering its ID.
    if (current.attempt && datasetId === current.dataset?.dataset_id) {
      const { sources, processing } = await requestApi('/api/v1/data/sources', { token: current.accessToken })
      if (!inScope(current)) return
      if (processing?.includes(current.attempt.id)) throw new Error('La importación sigue en curso.')
      const committed = sources.find(source => source.import_id === current.attempt.id)
      if (committed) targetId = committed.dataset_id
    }
    const notice = targetId ? await deleteDataset(targetId, current) : ''
    if (!inScope(current)) return
    if (datasetId && datasetId !== current.dataset?.dataset_id) {
      current.notice = notice
      clearActiveAnalysis(datasetId)
      current.sources = null
      await showSources(container)
      return
    }
    if (datasetId) clearActiveDataset(datasetId)
    current.queryController?.abort()
    window.clearTimeout(current.queryTimer)
    state = { ...emptyState(), accessToken: current.accessToken, notice }
    render(container)
  } catch {
    current.error = 'No se pudo confirmar la eliminación. Espera a que termine la operación y vuelve a intentarlo.'
  } finally {
    current.busy = false
    if (inScope(current)) render(container)
  }
}

async function showSources(container) {
  const current = state
  current.busy = true
  render(container)
  try {
    current.sources = await requestApi('/api/v1/data/sources', { token: current.accessToken })
  } catch {
    current.error = 'No se pudieron consultar tus fuentes activas. Inténtalo de nuevo.'
  } finally {
    current.busy = false
    if (inScope(current)) render(container)
  }
}

async function openExistingSource(container, datasetId) {
  const current = state
  if (!inScope(current) || current.busy || current.hydrating) return
  current.hydrating = true
  current.error = ''
  render(container)
  try {
    const result = await requestApi(`/api/v1/data/metadata/${encodeURIComponent(datasetId)}`, { token: current.accessToken })
    if (!inScope(current)) return
    current.dataset = { ...result, company_id: current.companyId }
    current.file = null
    current.fileDatasetId = ''
    current.page = 1
    current.search = ''
    current.pageData = { records: result.preview.slice(0, PAGE_SIZE), total_rows: result.rows, page: 1,
      page_size: PAGE_SIZE, total_pages: Math.ceil(result.rows / PAGE_SIZE) }
    setActiveDataset(current.dataset)
    render(container)
    startQuery(container, 1)
  } catch (error) {
    if (inScope(current)) current.error = error instanceof Error ? error.message : 'No se pudo abrir la fuente existente.'
  } finally {
    if (inScope(current)) { current.hydrating = false; render(container) }
  }
}

async function searchRegistryModels(container) {
  const current = state
  if (current.registryBusy || !inScope(current)) return
  current.registryBusy = true
  current.registryError = ''
  render(container)
  try {
    const query = new URLSearchParams({ offset: String(current.registryOffset), limit: '50', status: current.registryStatus })
    if (current.registrySearch) query.set('search', current.registrySearch)
    const result = await requestApi(`/api/v1/consolidation/models?${query}`, { token: current.accessToken })
    if (!inScope(current)) return
    current.registryModels = result.items ?? []
    current.registryTotal = result.total ?? 0
  } catch (error) {
    if (inScope(current)) current.registryError = error instanceof Error ? error.message : 'No se pudieron buscar modelos publicados.'
  } finally {
    if (inScope(current)) { current.registryBusy = false; render(container) }
  }
}

async function selectRegistryModel(container, modelId) {
  const current = state
  if (current.registryBusy || !inScope(current)) return
  current.registryBusy = true
  current.registryError = ''
  current.registryPreview = null
  current.registryVersions = []
  current.registryVersion = null
  current.registrySources = []
  current.registrySourceId = ''
  render(container)
  try {
    const model = await requestApi(`/api/v1/consolidation/models/${encodeURIComponent(modelId)}`, { token: current.accessToken })
    const versions = await requestApi(`/api/v1/consolidation/models/${encodeURIComponent(modelId)}/versions`, { token: current.accessToken })
    if (!inScope(current)) return
    current.registryModel = model
    current.registryVersions = versions
    current.registryVersion = versions.some((item) => item.version === model.current_version)
      ? model.current_version : versions[0]?.version ?? null
    current.registrySources = current.registryVersion
      ? await requestApi(`/api/v1/consolidation/models/${encodeURIComponent(modelId)}/versions/${current.registryVersion}/sources`, { token: current.accessToken })
      : []
    current.registrySourceId = current.registrySources[0]?.source_id ?? ''
  } catch (error) {
    if (inScope(current)) current.registryError = error instanceof Error ? error.message : 'No se pudo abrir el modelo publicado.'
  } finally {
    if (inScope(current)) { current.registryBusy = false; render(container) }
  }
}

async function selectRegistryVersion(container, version) {
  const current = state
  if (!current.registryModel || current.registryBusy || !inScope(current)) return
  current.registryBusy = true
  current.registryPreview = null
  current.registrySources = []
  current.registrySourceId = ''
  render(container)
  try {
    current.registrySources = await requestApi(
      `/api/v1/consolidation/models/${encodeURIComponent(current.registryModel.model_id)}/versions/${version}/sources`,
      { token: current.accessToken },
    )
    if (!inScope(current)) return
    current.registryVersion = version
    current.registrySourceId = current.registrySources[0]?.source_id ?? ''
  } catch (error) {
    if (inScope(current)) current.registryError = error instanceof Error ? error.message : 'No se pudo cargar la versión.'
  } finally {
    if (inScope(current)) { current.registryBusy = false; render(container) }
  }
}

async function previewRegistrySource(container) {
  const current = state
  if (!current.registryModel || !current.registryVersion || !current.registrySourceId || current.registryBusy) return
  current.registryBusy = true
  current.registryError = ''
  try {
    const path = `/api/v1/consolidation/models/${encodeURIComponent(current.registryModel.model_id)}/versions/${current.registryVersion}/sources/${encodeURIComponent(current.registrySourceId)}/preview?offset=0&limit=25`
    current.registryPreview = await requestApi(path, { token: current.accessToken })
  } catch (error) {
    if (inScope(current)) current.registryError = error instanceof Error ? error.message : 'No se pudo previsualizar la fuente publicada.'
  } finally {
    if (inScope(current)) { current.registryBusy = false; render(container) }
  }
}

async function consumeRegistrySource(container) {
  const current = state
  if (!current.registryModel || !current.registryVersion || !current.registrySourceId || current.busy) return
  current.busy = true
  current.error = ''
  render(container)
  try {
    const path = `/api/v1/consolidation/models/${encodeURIComponent(current.registryModel.model_id)}/versions/${current.registryVersion}/sources/${encodeURIComponent(current.registrySourceId)}/consume`
    const consumed = await requestApi(path, { method: 'POST', token: current.accessToken })
    if (!inScope(current)) {
      await deleteDataset(consumed.dataset_id, current)
      return
    }
    const metadata = await requestApi(`/api/v1/data/metadata/${encodeURIComponent(consumed.dataset_id)}`, { token: current.accessToken })
    if (!inScope(current)) {
      await deleteDataset(consumed.dataset_id, current)
      return
    }
    current.dataset = { ...metadata, ...consumed, company_id: current.companyId, mapping: metadata.mapping ?? {} }
    current.file = null
    current.fileDatasetId = ''
    current.search = ''
    current.page = 1
    current.pageData = { records: metadata.preview.slice(0, PAGE_SIZE), total_rows: metadata.rows, page: 1,
      page_size: PAGE_SIZE, total_pages: Math.ceil(metadata.rows / PAGE_SIZE) }
    current.notice = `Copia temporal de ${consumed.provenance.model_name} v${consumed.provenance.model_version}; la publicación original permanece intacta.`
    setActiveDataset(current.dataset)
    current.registryPreview = null
    render(container)
    startQuery(container, 1)
  } catch (error) {
    if (inScope(current)) current.error = error instanceof Error ? error.message : 'No se pudo incorporar la fuente publicada.'
  } finally {
    if (inScope(current)) { current.busy = false; render(container) }
  }
}

function renderSources(card, container, current) {
  const toggle = button(current.sources ? 'Ocultar mis fuentes' : 'Ver mis fuentes en memoria', 'data-native-button data-native-button--subtle', () => {
    if (!current.sources) return void showSources(container)
    current.sources = null
    render(container)
  }, { disabled: current.busy || current.hydrating })
  toggle.setAttribute('aria-expanded', String(Boolean(current.sources)))
  const panel = element('div', 'data-native-sources')
  panel.append(toggle)
  card.append(panel)
  if (!current.sources) return
  const { sources, idle_minutes: minutes } = current.sources
  const context = current.companyId ? 'en esta empresa' : 'en tu espacio personal'
  const count = sources.length === 1 ? '1 fuente' : `${sources.length} fuentes`
  panel.append(element('p', 'data-native-privacy', `Tienes ${count} ${context}. Caducan tras ${minutes} min sin uso. Liberar una fuente afecta también a otras pestañas que la utilicen.`))
  for (const source of sources) {
    const row = element('div', 'data-native-source-row')
    const active = source.dataset_id === current.dataset?.dataset_id
    row.append(element('span', 'data-native-privacy', `${source.filename} · ${(source.memory_bytes / 1048576).toFixed(2)} MiB · ${Math.floor(source.idle_seconds / 60)} min sin uso${active ? ' · Actual' : ''}`))
    if (!active) row.append(button('Liberar', 'data-native-button data-native-button--subtle', () => {
      if (window.confirm(`¿Liberar «${source.filename}»? Se perderán los cambios temporales de esta fuente.`)) {
        void clearFile(container, source.dataset_id)
      }
    }, { disabled: current.busy }))
    if (!active) row.append(button('Abrir fuente', 'data-native-button data-native-button--outline', () => {
      void openExistingSource(container, source.dataset_id)
    }, { disabled: current.busy || current.hydrating }))
    if (source.provenance?.space) row.append(element('small', 'data-native-privacy', 'Mi Espacio · V' + source.provenance.space.version))
    else if (source.provenance?.drive) row.append(element('small', 'data-native-privacy', driveInfo(source)))
    else if (source.provenance?.google_data) row.append(element('small', 'data-native-privacy', 'Resultado derivado de Google'))
    else if (source.provenance) row.append(element('small', 'data-native-privacy', `Modelo ${source.provenance.model_name} · v${source.provenance.model_version}`))
    panel.append(row)
  }
}

function renderPublishedModelPicker(card, container, current) {
  const panel = element('section', 'data-native-registry')
  const heading = element('div', 'data-native-card-heading')
  heading.append(element('span', 'data-native-icon', '◈'), element('div'))
  heading.lastChild.append(element('h2', '', 'Usar un modelo publicado'), element('p', '', 'Las fuentes publicadas son inmutables; al incorporarlas se crea una sesión de trabajo independiente.'))
  panel.append(heading)
  const filters = element('div', 'data-native-options data-native-registry-filters')
  const search = textInput({ name: 'registry-search', value: current.registrySearch, type: 'search', maxLength: 120, placeholder: 'Buscar modelo' })
  search.addEventListener('change', () => { current.registrySearch = search.value.trim(); current.registryOffset = 0 })
  const status = selectInput('registry-status', [
    { value: 'published', label: 'Publicado' }, { value: 'stale', label: 'Desactualizado' },
  ], current.registryStatus)
  status.addEventListener('change', () => { current.registryStatus = status.value; current.registryOffset = 0; void searchRegistryModels(container) })
  filters.append(field('Modelo', search), field('Estado', status))
  filters.append(button(current.registryBusy ? 'Buscando…' : 'Buscar modelos', 'data-native-button data-native-button--outline', () => { void searchRegistryModels(container) }, { disabled: current.registryBusy }))
  if (current.registryTotal > 50) {
    const pages = Math.ceil(current.registryTotal / 50)
    const page = Math.floor(current.registryOffset / 50) + 1
    filters.append(button('‹', 'data-native-page-button', () => { current.registryOffset = Math.max(0, current.registryOffset - 50); void searchRegistryModels(container) }, { disabled: current.registryBusy || page <= 1, ariaLabel: 'Modelos anteriores' }))
    filters.append(element('span', 'data-native-privacy', `Página ${page} de ${pages}`))
    filters.append(button('›', 'data-native-page-button', () => { current.registryOffset += 50; void searchRegistryModels(container) }, { disabled: current.registryBusy || page >= pages, ariaLabel: 'Modelos siguientes' }))
  }
  panel.append(filters)
  if (!current.registryModels.length) {
    panel.append(feedback('info', 'Busca modelos publicados en la empresa activa. Si no hay resultados, verifica el ámbito y el estado.'))
  } else {
    const modelSelect = selectInput('published-model', current.registryModels.map((model) => ({
      value: model.model_id, label: `${model.name} · ${model.category} · ${model.status}`,
    })), current.registryModel?.model_id ?? '', { placeholder: 'Selecciona un modelo' })
    modelSelect.addEventListener('change', () => { void selectRegistryModel(container, modelSelect.value) })
    panel.append(field('Modelo autorizado', modelSelect))
  }
  if (current.registryModel && current.registryVersions.length) {
    const versionSelect = selectInput('published-version', current.registryVersions.map((item) => ({
      value: String(item.version), label: `Versión ${item.version} · revisión ${item.source_revision}`,
    })), String(current.registryVersion ?? ''))
    versionSelect.disabled = current.registryBusy
    versionSelect.addEventListener('change', () => { void selectRegistryVersion(container, Number(versionSelect.value)) })
    const sourceSelect = selectInput('published-source', current.registrySources.map((source) => ({
      value: source.source_id, label: `${source.logical_name} · ${source.rows} filas · ${source.columns?.length ?? 0} columnas`,
    })), current.registrySourceId)
    sourceSelect.disabled = current.registryBusy || !current.registrySources.length
    sourceSelect.addEventListener('change', () => { current.registrySourceId = sourceSelect.value; current.registryPreview = null; render(container) })
    panel.append(field('Versión explícita', versionSelect), field('Fuente publicada', sourceSelect))
    const actions = element('div', 'data-native-actions')
    actions.append(button(current.registryBusy ? 'Cargando…' : 'Ver muestra', 'data-native-button data-native-button--outline', () => { void previewRegistrySource(container) }, { disabled: current.registryBusy || !current.registrySourceId }))
    actions.append(button(current.busy ? 'Incorporando…' : 'Usar en Datos Lineal', 'data-native-button', () => { void consumeRegistrySource(container) }, { disabled: current.busy || current.registryBusy || !current.registrySourceId }))
    panel.append(actions)
  }
  if (current.registryError) panel.append(feedback('error', current.registryError))
  if (current.registryPreview) {
    const preview = current.registryPreview
    panel.append(element('p', 'data-native-privacy', `${preview.rows.toLocaleString('es')} filas · ${preview.columns.length} columnas · preview paginado · SHA-256 ${preview.provenance.snapshot_sha256}`))
    panel.append(dataTable(preview.columns, preview.records, { wrapperClassName: 'native-table-wrap data-native-detail-table-scroll' }))
  }
  card.append(panel)
}

async function sendToProjected(container) {
  const current = state
  if (!current.dataset || current.busy) return
  current.error = ''
  current.busy = true
  render(container)
  try {
    const activeSource = getActiveDataset()
    const selectedCompanyId = getActiveCompanyId()
    if (activeSource?.company_id && selectedCompanyId && activeSource.company_id !== selectedCompanyId) {
      throw new Error('La fuente activa pertenece a otra empresa. Importa una nueva versión con la empresa correcta seleccionada.')
    }
    const companyId = selectedCompanyId || activeSource?.company_id || null
    const request = {
      source_type: 'dataset',
      dataset_id: current.dataset.dataset_id,
      mapping: projectedMapping(current.dataset.mapping),
      config: {
        agrupar: true, consolidar_equivalentes: false, usar_efectividad: true,
        efectividad_min: 50, usar_pendiente: true, usar_abc: true,
        abc_base: 'Unidades vendidas', abc_origen: 'Calculada por Arex', hist: 12,
        ventas_ultimo: null, ventas_actual: null, seguridad: 20, servicio: 95,
        leadtime: 7, min_pedido: 0, multiplo: 1, usar_maximo: true, transito_en_stock: false,
      },
    }
    if (companyId) request.company_id = companyId
    const validation = await requestApi('/api/v1/projected/validate', {
      method: 'POST', token: current.accessToken, body: request,
    })
    const missing = (validation.missing_required ?? []).map((item) => item.label).join(', ')
    const notice = validation.valid
      ? 'Fuente de Datos Lineal preparada para Proyectado; se utilizará el mismo dataset, sin volver a cargar el archivo.'
      : `Fuente transferida sin duplicar filas. Completa los mapeos requeridos en esta pantalla: ${missing || validation.warnings?.join(' ') || 'revisa los campos disponibles'}.`
    setActiveDataset({ ...current.dataset, company_id: companyId, source_kind: 'data-lineal', notice })
    navigate(validation.valid ? 'proyectado' : 'configuraciones')
  } catch (error) {
    if (inScope(current)) current.error = error instanceof Error ? error.message : 'No se pudo validar la fuente para Proyectado.'
  } finally {
    if (inScope(current)) {
      current.busy = false
      render(container)
    }
  }
}

async function exportRows(container) {
  const current = state
  if (!current.dataset || current.exportBusy) return
  current.exportBusy = true
  current.tableError = ''
  render(container)
  try {
    const baseName = current.dataset.filename.replace(/\.[^.]+$/, '') || 'arex'
    await downloadFile('/api/v1/data/export', {
      method: 'POST',
      token: current.accessToken,
      body: { dataset_id: current.dataset.dataset_id, search: current.search },
      filename: `${baseName}_export.csv`,
    })
  } catch (error) {
    if (inScope(current)) current.tableError = error instanceof Error ? error.message : 'No se pudo exportar la búsqueda.'
  } finally {
    if (inScope(current)) {
      current.exportBusy = false
      render(container)
    }
  }
}

function renderUpload(container) {
  const current = state
  const card = element('section', 'data-native-card')
  const cardHeading = element('div', 'data-native-card-heading')
  cardHeading.append(element('span', 'data-native-icon', '⇧'), element('div'))
  cardHeading.lastChild.append(element('h2', '', 'Importar nuevo archivo'), element('p', '', 'CSV, XLSX o XLSM · máximo 20 MB · tratamiento temporal'))
  const form = document.createElement('form')
  form.className = 'data-native-upload-form'
  const fileLabel = element('label', `data-native-file${current.file ? ' data-native-file--selected' : ''}`)
  const fileInput = textInput({ name: 'file', type: 'file' })
  fileInput.accept = '.csv,.xlsx,.xlsm'
  fileInput.className = 'data-native-file-input'
  fileInput.disabled = current.busy || current.hydrating
  fileInput.addEventListener('change', () => {
    const selected = fileInput.files?.[0] ?? null
    state.attempt = null
    state.notice = ''
    state.file = selected
    state.fileDatasetId = ''
    state.sheet = ''
    state.headerRow = 1
    state.error = ''
    render(container)
  })
  fileLabel.append(element('span', 'data-native-file-mark', '▤'))
  const fileCopy = element('span', 'data-native-file-copy')
  fileCopy.append(element('strong', '', current.file?.name ?? current.dataset?.filename ?? 'Selecciona un archivo para analizar'), element('small', '', current.file ? `${(current.file.size / 1048576).toFixed(2)} MB` : 'Puedes reemplazar la fuente seleccionando otro archivo.'))
  fileLabel.append(fileCopy, element('span', 'data-native-file-action', 'Examinar'), fileInput)

  const options = element('div', 'data-native-options')
  const canChangeSheet = Boolean(current.file && current.dataset?.dataset_id === current.fileDatasetId)
  const sheetControl = selectInput('sheet', canChangeSheet ? current.dataset?.sheets ?? [] : [], current.sheet, { placeholder: 'Selecciona una hoja' })
  sheetControl.disabled = !canChangeSheet || !current.dataset?.sheets.length || current.busy
  sheetControl.addEventListener('change', () => { state.sheet = sheetControl.value })
  options.append(field('Hoja Excel', sheetControl))
  const headerControl = textInput({ name: 'header-row', value: current.headerRow, type: 'number', min: 1, max: 50, required: true })
  headerControl.disabled = current.busy
  headerControl.addEventListener('input', () => { state.headerRow = Math.max(1, Math.min(50, Number(headerControl.value) || 1)) })
  options.append(field('Fila de encabezado', headerControl))
  const actions = element('div', 'data-native-actions')
  if (current.file || current.dataset) actions.append(button('Limpiar sesión temporal', 'data-native-button data-native-button--subtle', () => { void clearFile(container) }, { disabled: current.busy }))
  actions.append(button(current.busy ? 'Procesando…' : current.dataset ? 'Actualizar vista previa' : 'Analizar archivo', 'data-native-button', null, { type: 'submit', disabled: current.busy || current.hydrating || !current.file }))
  options.append(actions)
  form.append(fileLabel, options)
  form.addEventListener('submit', (event) => { void submitFile(container, event) })
  card.append(cardHeading, form)
  if (current.dataset && !current.hydrating && !current.busy) {
    saveControls(card, current.accessToken, current.dataset, null,
      current.fileDatasetId === current.dataset.dataset_id ? current.file : null, actions)
  }
  renderPublishedModelPicker(card, container, current)
  if (current.error) card.append(feedback('error', current.error))
  else if (current.notice) card.append(feedback('success', current.notice))
  card.append(element('p', 'data-native-privacy', 'La fuente es temporal y privada. Se libera al limpiarla, por inactividad o si el servidor se reinicia.'))
  renderSources(card, container, current)
  container.append(card)
}

function renderColumnMapping(container, dataset) {
  const details = element('details', 'data-native-column-mapping')
  const summary = element('summary', '', 'Ajustar mapeo de columnas para los análisis')
  const grid = element('div', 'data-native-column-mapping-grid')
  for (const [role, label] of mappingFields) {
    const assignedElsewhere = new Set(Object.entries(dataset.mapping ?? {})
      .filter(([assignedRole, column]) => assignedRole !== role && column)
      .map(([, column]) => column))
    const availableColumns = dataset.columns.filter((column) => !assignedElsewhere.has(column) || column === dataset.mapping?.[role])
    const options = [{ value: '', label: 'Sin asignar' }, ...availableColumns.map((column) => ({ value: column, label: column }))]
    const control = selectInput(role, options, dataset.mapping?.[role] ?? '')
    control.addEventListener('change', () => {
      const current = state
      if (!current.dataset || current.dataset.dataset_id !== dataset.dataset_id) return
      current.dataset.mapping = { ...(current.dataset.mapping ?? {}), [role]: control.value || null }
      setActiveDataset(current.dataset)
    })
    grid.append(field(label, control))
  }
  details.append(summary, grid)
  return details
}

async function updateDriveTable(container) {
  const current = state
  const previous = current.dataset
  current.busy = true
  current.error = current.notice = ''
  current.queryController?.abort()
  render(container)
  let candidate
  try {
    candidate = await refreshDrive(current.accessToken, previous)
    if (!inScope(current) || current.dataset !== previous) return
    if (!candidate) { current.notice = 'La tabla ya está actualizada.'; return }
    await commitDrive(current.accessToken, candidate)
    if (!inScope(current) || current.dataset !== previous) return
    current.dataset = candidate
    setActiveDataset(candidate)
    current.file = null
    current.page = 1
    current.search = ''
    current.pageData = { records: candidate.preview.slice(0, PAGE_SIZE), total_rows: candidate.rows, page: 1,
      page_size: PAGE_SIZE, total_pages: Math.ceil(candidate.rows / PAGE_SIZE) }
    current.notice = 'Fuente actualizada con las transformaciones guardadas.'
  } catch (error) {
    current.error = 'La tabla anterior se conserva. ' + error.message
  } finally {
    if (candidate && current.dataset !== candidate) releaseCandidate(current.accessToken, candidate)
    current.busy = false
    if (inScope(current)) render(container)
  }
}

function renderPreview(container) {
  const current = state
  const dataset = current.dataset
  if (!dataset) {
    const empty = element('section', 'data-native-empty')
    let title = 'Sin archivo cargado'
    let message = 'Selecciona un archivo y pulsa Analizar archivo para ver una muestra.'
    if (current.hydrating) {
      title = 'Recuperando fuente activa'
      message = 'Se está recuperando la vista previa de la fuente temporal.'
    } else if (current.file) {
      title = current.attempt ? 'Importación sin confirmar' : 'Archivo seleccionado'
      message = current.error ? 'Consulta tus fuentes en memoria antes de reintentar.' : current.file.name
    }
    empty.append(element('span', 'data-native-empty-icon', '▤'), element('h2', '', title), element('p', '', message))
    container.append(empty)
    return
  }

  const card = element('section', 'data-native-card data-native-preview')
  const header = element('div', 'data-native-preview-heading')
  header.append(element('div', '', ''))
  header.firstChild.append(element('span', 'data-native-kicker', 'RESULTADO REAL DE LA CARGA'), element('h2', '', dataset.filename))
  const stats = element('div', 'data-native-stats')
  stats.append(element('span', '', `${dataset.rows.toLocaleString('es')} filas`), element('span', '', `${dataset.columns.length.toLocaleString('es')} columnas`))
  if (dataset.selected_sheet) stats.append(element('span', '', `Hoja: ${dataset.selected_sheet}`))
  header.append(stats)
  card.append(header)
  if (dataset.provenance?.space) {
    card.append(feedback('info', 'Copia de trabajo de Mi Espacio · V' + dataset.provenance.space.version + '. Los cambios son temporales hasta que confirmes el guardado.'))
  } else if (dataset.provenance?.drive) {
    if (dataset.provenance.drive.id) card.append(button(current.busy ? 'Actualizando…' : 'Actualizar datos',
      'data-native-button data-native-button--outline', () => updateDriveTable(container), { disabled: current.busy }))
    card.append(feedback('info', driveInfo(dataset) + '. Las ediciones locales no cambian el original.'))
  } else if (dataset.provenance?.google_data) {
    card.append(feedback('info', 'Resultado derivado de Google · Copia de trabajo en AREX.'))
  } else if (dataset.provenance) {
    card.append(feedback('info', `Origen publicado: ${dataset.provenance.model_name} · versión ${dataset.provenance.model_version} · snapshot ${dataset.provenance.snapshot_sha256}. Esta sesión es una copia derivada e independiente.`))
  }

  const mapping = element('div', 'data-native-mapping')
  mapping.append(element('strong', '', 'Roles detectados'))
  const detected = Object.entries(dataset.mapping ?? {}).filter(([, column]) => column)
  if (detected.length) {
    for (const [role, column] of detected) mapping.append(element('span', 'data-native-chip', `${role}: ${column}`))
  } else {
    mapping.append(element('small', '', 'No se reconocieron nombres de columna automáticamente.'))
  }
  card.append(mapping)
  card.append(renderColumnMapping(container, dataset))
  card.append(feedback('info', 'Puedes cambiar de módulo sin volver a cargar la fuente. Exporta tus cambios antes de reemplazarla o limpiarla.'))
  const projectedActions = element('div', 'data-native-actions')
  projectedActions.append(button(current.busy ? 'Validando…' : 'Enviar a Proyectado', 'data-native-button', () => { void sendToProjected(container) }, { disabled: current.busy || current.hydrating }))
  card.append(projectedActions)

  const toolbar = element('div', 'data-native-toolbar')
  const search = textInput({ name: 'search', value: current.search, type: 'search', placeholder: 'Buscar en todas las columnas…', maxLength: 200 })
  search.setAttribute('aria-label', 'Buscar en todas las columnas')
  search.addEventListener('input', () => {
    state.search = search.value.slice(0, 200)
    state.page = 1
    state.tableError = ''
    startQuery(container, 1, { preserveSearchFocus: true })
  })
  const searchLabel = element('label', 'data-native-search')
  searchLabel.append(element('span', '', '⌕'), search)
  toolbar.append(searchLabel, button(current.exportBusy ? 'Preparando…' : 'Exportar CSV', 'data-native-button data-native-button--outline', () => { void exportRows(container) }, { disabled: current.exportBusy || current.tableBusy }))
  card.append(toolbar)
  if (current.tableError) card.append(feedback('error', current.tableError))
  if (current.tableBusy) card.append(feedback('info', 'Consultando registros…'))

  const records = current.pageData?.records ?? (!current.search ? dataset.preview.slice(0, PAGE_SIZE) : [])
  card.append(dataTable(dataset.columns, records, {
    wrapperClassName: 'native-table-wrap data-native-detail-table-scroll',
    emptyText: current.search ? 'No se encontraron registros para esta búsqueda.' : 'No hay filas para mostrar.',
  }))
  const totalRows = current.pageData?.total_rows ?? (!current.search ? dataset.rows : 0)
  const totalPages = current.pageData?.total_pages ?? (!current.search ? Math.ceil(dataset.rows / PAGE_SIZE) : 0)
  const firstRow = totalRows ? (current.page - 1) * PAGE_SIZE + 1 : 0
  const lastRow = totalRows ? Math.min((current.page - 1) * PAGE_SIZE + records.length, totalRows) : 0
  const pagination = element('div', 'data-native-pagination')
  pagination.append(element('span', '', `Mostrando ${firstRow.toLocaleString('es')}–${lastRow.toLocaleString('es')} de ${totalRows.toLocaleString('es')} filas`))
  const controls = element('div', 'data-native-pagination-controls')
  controls.append(button('‹', 'data-native-page-button', () => startQuery(container, Math.max(1, current.page - 1)), { disabled: current.tableBusy || current.page <= 1, ariaLabel: 'Página anterior' }))
  controls.append(element('span', '', `Página ${current.page.toLocaleString('es')} de ${Math.max(1, totalPages).toLocaleString('es')}`))
  controls.append(button('›', 'data-native-page-button', () => startQuery(container, Math.min(totalPages, current.page + 1)), { disabled: current.tableBusy || current.page >= totalPages, ariaLabel: 'Página siguiente' }))
  pagination.append(controls)
  card.append(pagination, element('p', 'data-native-footnote', 'La búsqueda se aplica a todas las columnas; la exportación incluye todas las filas coincidentes y no solo la página visible.'))
  container.append(card)
}

function render(container) {
  container.replaceChildren(heading())
  if (!state.busy && !state.hydrating) {
    spacePicker(container, state.accessToken, 'Datos Lineal', copy => { void restoreActiveDataset(container, state.accessToken, copy) })
    drivePanel(container, state.accessToken, 'Datos Lineal', copy => {
      state.error = state.notice = state.search = ''
      void restoreActiveDataset(container, state.accessToken, copy)
    }, state.dataset)
  }
  renderUpload(container)
  renderPreview(container)
}

async function restoreActiveDataset(container, accessToken, source) {
  const current = state
  current.hydrating = true
  render(container)
  try {
    const result = await requestApi(`/api/v1/data/metadata/${encodeURIComponent(source.dataset_id)}`, { token: accessToken })
    if (!inScope(current) || getActiveDataset()?.dataset_id !== source.dataset_id) return
    current.dataset = {
      ...result,
      version: source.version, company_id: source.company_id,
      selected_sheet: source.selected_sheet ?? result.selected_sheet,
      header_row: source.header_row ?? result.header_row,
      provenance: source.provenance ?? result.provenance ?? null,
      mapping: { ...result.mapping, ...(source.mapping ?? {}) },
    }
    current.file = null
    current.fileDatasetId = ''
    current.sheet = current.dataset.selected_sheet ?? ''
    current.headerRow = current.dataset.header_row
    current.page = 1
    current.pageData = {
      records: result.preview.slice(0, PAGE_SIZE),
      total_rows: result.rows,
      page: 1,
      page_size: PAGE_SIZE,
      total_pages: Math.ceil(result.rows / PAGE_SIZE),
    }
  } catch (error) {
    if (inScope(current)) {
      current.error = error instanceof Error ? error.message : 'No se pudo recuperar la fuente temporal.'
      if (error.status === 404) forgetSource(current, source.dataset_id)
    }
  } finally {
    if (inScope(current)) {
      current.hydrating = false
      render(container)
    }
  }
}

export function renderDataLineal(container, accessToken) {
  bindAgent('datos-lineal', () => ({ source: state.dataset }), {
    'dataset-updated': result => {
      if (state.dataset?.dataset_id === result.dataset_id) {
        Object.assign(state.dataset, result)
        startQuery(container)
      }
    }
  })
  if (!inScope(state) || (state.accessToken && state.accessToken !== accessToken)) {
    state.queryController?.abort()
    window.clearTimeout(state.queryTimer)
    state = emptyState()
  }
  state.accessToken = accessToken
  const source = getActiveDataset()
  if (source?.dataset_id && (source.dataset_id !== state.dataset?.dataset_id || source.version !== state.dataset?.version) && !state.hydrating) {
    void restoreActiveDataset(container, accessToken, source)
    return
  }
  render(container)
}

export function disposeDataLineal() {
  unbindAgent()
  state.queryController?.abort()
  window.clearTimeout(state.queryTimer)
  state.queryController = undefined
  state.queryTimer = undefined
  state.tableBusy = false
}
