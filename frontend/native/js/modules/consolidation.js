import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { getActiveCompanyId } from '../services/active-company.js'
import { getDatasetOwner } from '../services/active-dataset.js'
import { downloadFile, requestApi } from '../services/api-client.js'
import { bindAgent, unbindAgent, emit } from '../services/agent.js'
import { previewPanel, previewToggle, projectView, syncPreview } from './consolidation-preview.js'
import { arrangeModel, renderDataModeler } from './consolidation-modeler.js'
import { renderDataQuality, renderDataTransformations } from './consolidation-transformations.js'
import { createMdmDraft, renderMdmWorkspace } from './consolidation-mdm.js'
import { renderAnalyticalWorkspace, renderDashboardAnalyticsResult } from './consolidation-analytics.js?v=20261218-temporal-comparisons'
import { renderModelRegistry } from './consolidation-model-registry.js'

const MAX_FILES = 10
const MAX_FILE_BYTES = 20 * 1024 * 1024
const MAX_TOTAL_BYTES = 50 * 1024 * 1024
const PAGE_SIZE = 50

const tabs = [
  ['summary', 'Resumen', true],
  ['sources', 'Fuentes de Datos', true],
  ['profile', 'Perfilado de Datos', true],
  ['relationships', 'Relaciones Inteligentes', true],
  ['model', 'Modelador de Datos', true],
  ['transformations', 'Transformaciones', true],
  ['quality', 'Calidad de Datos', true],
  ['analytics', 'Análisis de Datos', true],
  ['mdm', 'Datos Maestros', true],
  ['results', 'Resultados', true],
  ['saved', 'Modelos Guardados', true],
]

function emptyState(scope, accessToken) {
  return {
    scope,
    accessToken,
    companyId: getActiveCompanyId(),
    container: null,
    initialized: false,
    projects: [],
    project: null,
    projectId: '',
    sources: [],
    relationships: [],
    model: { tables: [], viewport: { x: 0, y: 0, zoom: 1 } },
    modelDraft: { tables: [], viewport: { x: 0, y: 0, zoom: 1 } },
    modelRevision: 0,
    modelCanvasView: {},
    modelDirty: false,
    modelDiagnostics: null,
    modelAutoBuildStatus: '',
    modelAutoBuildError: '',
    modelProfiles: {},
    processingRevision: 0,
    pipelines: [],
    selectedPipelineId: '',
    pipelineDraft: null,
    editingStepId: '',
    pipelinePreview: null,
    pipelineExecution: null,
    qualityRules: [],
    qualitySourceId: '',
    qualityReport: null,
    qualityOffset: 0,
    analyticsCatalog: null,
    analyticsRevision: 0,
    analyticsIndicators: null,
    selectedAnalyticsIndicatorId: '',
    analyticsIndicatorMappings: {},
    analyticsIndicatorSearch: '',
    analyticsIndicatorCategory: '',
    analyticsIndicatorPreview: null,
    analyticsSubtab: 'explorer',
    analyticsQuery: { fact_source_id: null, dimension_ids: [], measure_ids: [], filters: [], sort_by: [], offset: 0, limit: 100 },
    analyticsResult: null,
    analyticsDiagnostics: null,
    analyticsDrillthrough: null,
    analyticsDrillthroughRequest: null,
    mdmDomains: [],
    mdmRuns: [],
    mdmRunTotal: 0,
    mdmRunOffset: 0,
    mdmDomain: null,
    mdmDraft: null,
    mdmSubtab: 'summary',
    mdmRun: null,
    mdmCandidates: [],
    mdmCandidateTotal: 0,
    mdmCandidateOffset: 0,
    mdmCandidateFilters: { search: '', status: '', strategy: '', source_id: '', has_contradiction: '', min_score: '', max_score: '' },
    mdmCandidateFilterDraft: { search: '', status: '', strategy: '', source_id: '', has_contradiction: '', min_score: '', max_score: '' },
    mdmGoldenRecords: { total: 0, records: [] },
    mdmGoldenOffset: 0,
    mdmSelectedMasterId: '',
    mdmMembers: { total: 0, members: [] },
    mdmMemberOffset: 0,
    mdmRelations: { total: 0, relations: [] },
    mdmRelationOffset: 0,
    mdmDictionary: { total: 0, entries: [] },
    mdmDictionaryOffset: 0,
    mdmAudit: { total: 0, events: [] },
    mdmAuditOffset: 0,
    mdmPreview: null,
    mdmPreviewOffset: 0,
    mdmPreviewSourceId: '',
    mdmPreviewAttributeId: '',
    mdmPublication: null,
    savedModels: [],
    savedModelsTotal: 0,
    savedModelsOffset: 0,
    savedModelsLimit: 25,
    savedModelsSearch: '',
    savedModelsStatus: '',
    savedModelsCategory: '',
    savedModelsAfter: '',
    savedModelsBefore: '',
    savedModel: null,
    savedModelVersions: [],
    savedModelVersion: null,
    selectedModelTableId: '',
    selectedModelRelationshipId: '',
    linealSources: null,
    files: [],
    fileConfigs: [],
    inspected: [],
    selectedSourceId: '',
    loadingSourceId: '',
    preview: null,
    assistantPreview: null,
    profile: null,
    initialProfile: null,
    initialProfileBusy: false,
    initialProfileError: '',
    initialProfileGeneration: 0,
    automaticReport: null,
    automaticReportBusy: false,
    automaticReportError: '',
    automaticReportGeneration: 0,
    tab: 'summary',
    showProjectForm: false,
    busy: '',
    error: '',
    notice: '',
  }
}

let state = emptyState('', '')

function api(current, path, options = {}) {
  return requestApi(path, {
    token: current.accessToken,
    companyId: current.companyId,
    ...options,
  })
}

function projectPath(current, suffix = '') {
  return `/api/v1/consolidation/projects/${encodeURIComponent(current.projectId)}${suffix}`
}

async function refreshModelConfiguration(current, { preserveDraft = false } = {}) {
  if (!current.projectId) return
  const projectId = current.projectId
  const response = await api(current, projectPath(current, '/model'))
  if (state !== current || current.projectId !== projectId) return
  current.model = response.model ?? { tables: [], viewport: { x: 0, y: 0, zoom: 1 } }
  current.modelRevision = response.revision ?? 0
  current.processingRevision = current.modelRevision
  if (!preserveDraft || !current.modelDirty) current.modelDraft = JSON.parse(JSON.stringify(current.model))
}

async function saveModelDraft(current) {
  if (!current.modelDirty) return
  const saved = await api(current, projectPath(current, '/model'), {
    method: 'PUT',
    body: { ...current.modelDraft, expected_revision: current.modelRevision },
  })
  current.model = saved.model
  current.modelDraft = JSON.parse(JSON.stringify(saved.model))
  syncConfigurationRevision(current, saved.revision)
  current.modelDirty = false
}

function syncConfigurationRevision(current, revision) {
  current.analyticsRevision = revision
  current.processingRevision = revision
  current.modelRevision = revision
  if (current.project?.storage_mode === 'persistent') {
    current.project = { ...current.project, version: revision }
    current.projects = current.projects.map((project) => project.project_id === current.projectId ? current.project : project)
  }
}

async function savePipelineDraft(current) {
  const saved = await api(current, projectPath(current, `/pipelines/${encodeURIComponent(current.selectedPipelineId)}`), {
    method: 'PUT', body: pipelineRequestBody(current.pipelineDraft, current.processingRevision),
  })
  syncConfigurationRevision(current, saved.revision)
  current.pipelines = current.pipelines.map((item) => item.pipeline_id === saved.pipeline.pipeline_id ? saved.pipeline : item)
  current.pipelineDraft = JSON.parse(JSON.stringify(saved.pipeline))
  return saved
}

function catalogUpdateBody(catalog, expectedRevision) {
  return {
    ...catalog,
    expected_revision: expectedRevision,
    measures: (catalog.measures ?? []).map(({ dependencies, ...measure }) => measure),
  }
}

async function reloadAnalyticsCatalog(current) {
  if (!current.projectId) return
  const projectId = current.projectId
  const response = await api(current, projectPath(current, '/analytics/catalog'))
  if (state !== current || current.projectId !== projectId) return
  current.analyticsCatalog = response.catalog
  current.analyticsRevision = response.revision
  current.analyticsResult = null
  current.analyticsDiagnostics = null
  current.analyticsDrillthrough = null
  current.analyticsDrillthroughRequest = null
  current.analyticsIndicatorPreview = null
  current.analyticsIndicators = null
  syncConfigurationRevision(current, response.revision)
}

async function ensureAutomaticModel(current) {
  if (!current.projectId || !current.sources.length || current.model?.auto_generated === false) return
  if (current.model?.tables?.length && !current.model?.auto_generated) return
  const projectId = current.projectId
  try {
    const response = await api(current, projectPath(current, '/model/auto-build'), { method: 'POST' })
    if (state !== current || current.projectId !== projectId) return
    current.model = response.model ?? current.model
    current.modelDraft = JSON.parse(JSON.stringify(current.model))
    current.modelDiagnostics = response.diagnostics ?? current.modelDiagnostics
    current.modelAutoBuildStatus = response.status ?? ''
    current.modelAutoBuildError = ''
    syncConfigurationRevision(current, response.revision ?? current.modelRevision)
    if (response.status === 'built') await reloadAnalyticsCatalog(current)
  } catch (error) {
    if (state === current && current.projectId === projectId) {
      current.modelAutoBuildError = error instanceof Error
        ? error.message : 'No se pudo preparar automáticamente el mapa del modelo.'
    }
  }
}

async function reloadAnalyticsIndicators(current) {
  if (!current.projectId) return
  const projectId = current.projectId
  const response = await api(current, projectPath(current, '/analytics/indicators'))
  if (state !== current || current.projectId !== projectId) return
  current.analyticsIndicators = response
}

function resetMdmWorkspace(current) {
  if (current.mdmPollTimer) clearTimeout(current.mdmPollTimer)
  current.mdmPollTimer = null
  current.mdmSubtab = 'summary'
  current.mdmDomains = []
  current.mdmRuns = []
  current.mdmRunTotal = 0
  current.mdmRunOffset = 0
  current.mdmDomain = null
  current.mdmDraft = null
  current.mdmRun = null
  current.mdmCandidates = []
  current.mdmCandidateTotal = 0
  current.mdmCandidateOffset = 0
  current.mdmCandidateFilters = { search: '', status: '', strategy: '', source_id: '', has_contradiction: '', min_score: '', max_score: '' }
  current.mdmCandidateFilterDraft = { ...current.mdmCandidateFilters }
  current.mdmGoldenRecords = { total: 0, records: [] }
  current.mdmGoldenOffset = 0
  current.mdmSelectedMasterId = ''
  current.mdmMembers = { total: 0, members: [] }
  current.mdmMemberOffset = 0
  current.mdmRelations = { total: 0, relations: [] }
  current.mdmRelationOffset = 0
  current.mdmDictionary = { total: 0, entries: [] }
  current.mdmDictionaryOffset = 0
  current.mdmAudit = { total: 0, events: [] }
  current.mdmAuditOffset = 0
  current.mdmPreview = null
  current.mdmPreviewOffset = 0
  current.mdmPreviewSourceId = ''
  current.mdmPreviewAttributeId = ''
  current.mdmPublication = null
}

function scheduleMdmPoll(current, domainId, runId, delay = 1200) {
  if (current.mdmPollTimer) clearTimeout(current.mdmPollTimer)
  const projectId = current.projectId
  const companyId = current.companyId
  current.mdmPollTimer = setTimeout(async () => {
    current.mdmPollTimer = null
    if (state !== current || current.projectId !== projectId || current.companyId !== companyId
      || current.mdmDomain?.domain_id !== domainId || current.mdmRun?.run_id !== runId) return
    try {
      const path = projectPath(current, `/mdm/domains/${encodeURIComponent(domainId)}/runs/${encodeURIComponent(runId)}`)
      const response = await api(current, path)
      if (state !== current || current.projectId !== projectId || current.companyId !== companyId
        || current.mdmDomain?.domain_id !== domainId || current.mdmRun?.run_id !== runId) return
      const wasCompleted = current.mdmRun.status === 'completed'
      current.mdmRun = response
      if (response.status === 'completed' && !wasCompleted) await reloadMdmCandidates(current, 0)
      if (['pending', 'running', 'cancellation_requested'].includes(response.status)) {
        scheduleMdmPoll(current, domainId, runId)
      } else if (response.status === 'completed') {
        current.notice = `Ejecución ${runId} completada: ${response.metrics?.candidates_for_review ?? 0} candidatos requieren revisión.`
      } else if (response.status === 'cancelled') {
        current.notice = `Ejecución cancelada: ${response.cancel_reason ?? 'solicitud del usuario'}.`
      } else if (response.status === 'failed' || response.status === 'stale') {
        current.notice = response.error?.message ?? `La ejecución terminó con estado ${response.status}.`
      }
      render(current.container)
    } catch (error) {
      if (state !== current || current.projectId !== projectId || current.companyId !== companyId) return
      const status = error?.status ?? error?.statusCode
      if (![401, 403, 404].includes(status) && ['pending', 'running', 'cancellation_requested'].includes(current.mdmRun?.status)) {
        scheduleMdmPoll(current, domainId, runId, 5000)
      }
    }
  }, delay)
}

async function loadMdmData(current, domainId = current.mdmDomain?.domain_id) {
  if (!current.projectId || !domainId || current.project?.storage_mode !== 'persistent') return
  const projectId = current.projectId
  const domain = current.mdmDomains.find((item) => item.domain_id === domainId)
  if (!domain) return
  const domainChanged = current.mdmDomain?.domain_id !== domainId
  current.mdmDomain = domain
  if (domainChanged) {
    current.mdmCandidateFilters = { search: '', status: '', strategy: '', source_id: '', has_contradiction: '', min_score: '', max_score: '' }
    current.mdmCandidateFilterDraft = { ...current.mdmCandidateFilters }
    current.mdmRunOffset = 0
    current.mdmGoldenOffset = 0
    current.mdmRelationOffset = 0
    current.mdmDictionaryOffset = 0
    current.mdmAuditOffset = 0
    current.mdmMemberOffset = 0
    current.mdmPreviewOffset = 0
  }
  current.mdmDraft = { ...JSON.parse(JSON.stringify(domain)), expected_revision: domain.revision }
  current.mdmPreviewSourceId = domain.source_mappings[0]?.source_id ?? ''
  current.mdmPreviewAttributeId = domain.attributes[0]?.attribute_id ?? ''
  const base = projectPath(current, `/mdm/domains/${encodeURIComponent(domainId)}`)
  const [runs, goldenRecords, relations, dictionary, audit, publication] = await Promise.all([
    api(current, `${base}/runs?offset=${current.mdmRunOffset}&limit=25`),
    api(current, `${base}/golden-records?offset=${current.mdmGoldenOffset}&limit=50`),
    api(current, `${base}/relations?offset=${current.mdmRelationOffset}&limit=50`),
    api(current, `${base}/dictionary?offset=${current.mdmDictionaryOffset}&limit=50`),
    api(current, `${base}/audit?offset=${current.mdmAuditOffset}&limit=50`), api(current, `${base}/publication`),
  ])
  if (state !== current || current.projectId !== projectId || current.mdmDomain?.domain_id !== domainId) return
  current.mdmRuns = runs.runs
  current.mdmRunTotal = runs.total
  if (current.mdmRunOffset === 0 || !current.mdmRun) current.mdmRun = runs.runs[0] ?? null
  current.mdmGoldenRecords = goldenRecords
  current.mdmRelations = relations
  current.mdmDictionary = dictionary
  current.mdmAudit = audit
  current.mdmPublication = publication.publication
  current.mdmSelectedMasterId = ''
  current.mdmMembers = { total: 0, members: [] }
  current.mdmCandidateOffset = 0
  current.mdmCandidates = []
  current.mdmCandidateTotal = 0
  if (['pending', 'running', 'cancellation_requested'].includes(current.mdmRun?.status)) {
    scheduleMdmPoll(current, domainId, current.mdmRun.run_id)
  }
  if (current.mdmRun?.status === 'completed') {
    await reloadMdmCandidates(current, 0)
    if (state !== current || current.projectId !== projectId || current.mdmDomain?.domain_id !== domainId) return
  }
}

async function loadMdmCollectionPage(current, collection, offset) {
  const domainId = current.mdmDomain?.domain_id
  if (!domainId) return
  const base = projectPath(current, `/mdm/domains/${encodeURIComponent(domainId)}`)
  const pageSize = collection === 'runs' ? 25 : 50
  const suffix = {
    runs: '/runs', golden: '/golden-records',
    members: `/golden-records/${encodeURIComponent(current.mdmSelectedMasterId)}/members`,
    relations: '/relations', dictionary: '/dictionary', audit: '/audit',
  }[collection]
  if (!suffix) return
  const response = await api(current, `${base}${suffix}?offset=${offset}&limit=${pageSize}`)
  if (state !== current || current.mdmDomain?.domain_id !== domainId) return
  if (collection === 'runs') {
    current.mdmRuns = response.runs
    current.mdmRunTotal = response.total
    current.mdmRunOffset = offset
  } else {
    const target = { golden: 'mdmGoldenRecords', members: 'mdmMembers', relations: 'mdmRelations', dictionary: 'mdmDictionary', audit: 'mdmAudit' }[collection]
    const offsetTarget = { golden: 'mdmGoldenOffset', members: 'mdmMemberOffset', relations: 'mdmRelationOffset', dictionary: 'mdmDictionaryOffset', audit: 'mdmAuditOffset' }[collection]
    current[target] = response
    current[offsetTarget] = offset
  }
}

async function loadMdmPreview(current, offset = 0) {
  const domainId = current.mdmDomain?.domain_id
  if (!domainId || !current.mdmPreviewSourceId || !current.mdmPreviewAttributeId) return
  current.mdmPreview = await api(current, projectPath(current, `/mdm/domains/${encodeURIComponent(domainId)}/preview`), {
    method: 'POST', body: {
      source_id: current.mdmPreviewSourceId, attribute_id: current.mdmPreviewAttributeId,
      offset, limit: 50,
    },
  })
  current.mdmPreviewOffset = offset
}

async function reloadMdmDomains(current, selectedDomainId = '') {
  if (!current.projectId || current.project?.storage_mode !== 'persistent') return
  const projectId = current.projectId
  const response = await api(current, projectPath(current, '/mdm/domains'))
  if (state !== current || current.projectId !== projectId) return
  current.mdmDomains = response.domains
  const nextId = selectedDomainId || current.mdmDomain?.domain_id || response.domains[0]?.domain_id
  if (!nextId) {
    current.mdmDomain = null
    current.mdmDraft ??= createMdmDraft(current.sources)
    return
  }
  await loadMdmData(current, nextId)
}

async function reloadMdmCandidates(current, offset = 0) {
  if (!current.mdmRun || !current.mdmDomain) return
  const params = new URLSearchParams({ offset: String(offset), limit: '25' })
  for (const [key, value] of Object.entries(current.mdmCandidateFilters ?? {})) {
    if (value !== '' && value != null) params.set(key, String(value))
  }
  const path = projectPath(current, `/mdm/domains/${encodeURIComponent(current.mdmDomain.domain_id)}/runs/${encodeURIComponent(current.mdmRun.run_id)}/candidates?${params}`)
  const response = await api(current, path)
  if (state !== current) return
  current.mdmCandidates = response.candidates
  current.mdmCandidateTotal = response.total
  current.mdmCandidateOffset = offset
}

function indicatorPreviewQuery(current, mappings) {
  const firstMeasure = Object.values(mappings).find(Boolean)
  if (!firstMeasure) return null
  const query = current.analyticsQuery
  return {
    fact_source_id: null,
    dimension_ids: query.dimension_ids ?? [],
    measure_ids: [firstMeasure],
    filters: query.filters ?? [],
    time_context: query.time_context ?? null,
    rolling_window: query.rolling_window ?? null,
    sort_by: [], matrix: null, visualization: { type: 'table' },
    include_subtotals: false, drill_context: null, offset: 0, limit: 100,
  }
}

async function previewAnalyticsIndicator(current, config) {
  const response = await api(current, projectPath(current, '/analytics/indicators/preview'), {
    method: 'POST',
    body: {
      ...config, expected_revision: current.analyticsRevision,
      query: indicatorPreviewQuery(current, config.mappings),
    },
  })
  current.analyticsIndicatorPreview = { ...response, request: config }
}

async function saveAnalyticsIndicator(current, config) {
  const saved = await api(current, projectPath(current, '/analytics/indicators'), {
    method: 'POST', body: { ...config, expected_revision: current.analyticsRevision },
  })
  current.analyticsCatalog = saved.catalog
  current.analyticsRevision = saved.revision
  syncConfigurationRevision(current, saved.revision)
  current.analyticsIndicators = await api(current, projectPath(current, '/analytics/indicators'))
  current.analyticsQuery = {
    ...current.analyticsQuery,
    fact_source_id: null,
    measure_ids: [saved.measure.measure_id],
    visualization: { type: 'table', dimension_id: null, measure_id: saved.measure.measure_id, trend_direction: 'neutral' },
    matrix: null,
    offset: 0,
  }
  current.analyticsSubtab = 'explorer'
  current.analyticsIndicatorPreview = null
  current.analyticsDrillthrough = null
  current.notice = `Indicador «${saved.measure.name}» guardado en la revisión ${saved.revision}; la plantilla del sistema permanece inmutable.`
}

async function executeAnalyticsDrillthrough(current, drillRequest) {
  const query = { ...(drillRequest.query ?? current.analyticsQuery), measure_ids: [drillRequest.measure_id], matrix: null, include_subtotals: false }
  const payload = {
    expected_revision: current.analyticsRevision,
    measure_id: drillRequest.measure_id,
    query,
    dimension_keys: drillRequest.dimension_keys ?? {},
    columns: drillRequest.columns ?? [],
    columns_by_source: drillRequest.columns_by_source ?? {},
    search: drillRequest.search ?? '',
    sort_by: [],
    sort_by_by_source: drillRequest.sort_by_by_source ?? {},
    offset: drillRequest.offset ?? 0,
    limit: 50,
  }
  const response = await api(current, projectPath(current, '/analytics/drill-through'), { method: 'POST', body: payload })
  current.analyticsDrillthroughRequest = { ...drillRequest, query }
  current.analyticsDrillthrough = response
}

async function saveAnalyticsCatalog(current, catalog) {
  const saved = await api(current, projectPath(current, '/analytics/catalog'), {
    method: 'PUT', body: catalogUpdateBody(catalog, current.analyticsRevision),
  })
  current.analyticsCatalog = saved.catalog
  current.analyticsRevision = saved.revision
  syncConfigurationRevision(current, saved.revision)
  current.analyticsResult = null
  current.analyticsDiagnostics = null
  current.analyticsIndicators = null
  current.analyticsIndicatorPreview = null
  current.analyticsDrillthrough = null
  current.notice = `Catálogo semántico guardado en la revisión ${saved.revision}.`
}

async function approveSemanticMeasures(current, detail) {
  if (detail?.project_id !== current.projectId || !Array.isArray(detail.measures) || !detail.measures.length) return
  const saved = await api(current, projectPath(current, '/analytics/measures/approve'), {
    method: 'POST',
    body: {
      expected_revision: detail.expected_revision,
      approve_business_definition: true,
      measures: detail.measures,
    },
  })
  current.analyticsCatalog = saved.catalog
  current.analyticsResult = null
  current.analyticsDiagnostics = null
  current.analyticsIndicators = null
  current.analyticsIndicatorPreview = null
  current.analyticsDrillthrough = null
  syncConfigurationRevision(current, saved.revision)
  const durability = current.project?.storage_mode === 'persistent'
    ? 'El proyecto es persistente.'
    : 'Este proyecto es temporal y sus medidas expirarán junto con el proyecto.'
  current.notice = `Definición(es) aprobada(s) y guardada(s) en la revisión ${saved.revision}. ${durability} Las medidas permanecen no conciliadas y no certificadas.`
}

async function versionSemanticMeasure(current, measure) {
  const saved = await api(current, projectPath(current, '/analytics/measures/approve'), {
    method: 'POST',
    body: {
      expected_revision: current.analyticsRevision,
      approve_business_definition: true,
      measures: [measure],
    },
  })
  current.analyticsCatalog = saved.catalog
  current.analyticsResult = null
  current.analyticsDiagnostics = null
  current.analyticsIndicators = null
  current.analyticsIndicatorPreview = null
  current.analyticsDrillthrough = null
  syncConfigurationRevision(current, saved.revision)
  current.notice = `Nueva versión ${measure.expected_measure_version + 1} guardada y aprobada; queda no conciliada y no certificada.`
}

async function archiveSemanticMeasure(current, measure) {
  const saved = await api(current, projectPath(current, `/analytics/measures/${encodeURIComponent(measure.measure_id)}/archive`), {
    method: 'POST',
    body: {
      expected_revision: current.analyticsRevision,
      expected_measure_version: measure.governance.version,
    },
  })
  current.analyticsCatalog = saved.catalog
  current.analyticsResult = null
  current.analyticsDiagnostics = null
  current.analyticsIndicators = null
  current.analyticsIndicatorPreview = null
  current.analyticsDrillthrough = null
  syncConfigurationRevision(current, saved.revision)
  current.notice = `Medida archivada en la revisión ${saved.revision}; el historial se conserva.`
}

async function executeAnalyticsQuery(current, timeContext = null, savedQuery = null) {
  const query = JSON.parse(JSON.stringify(savedQuery ?? current.analyticsQuery))
  if (timeContext) {
    query.time_context = timeContext
    query.rolling_window = null
  }
  current.analyticsQuery = query
  current.analyticsResult = null
  current.analyticsDrillthrough = null
  current.analyticsDrillthroughRequest = null
  const validated = await api(current, projectPath(current, '/analytics/validate'), { method: 'POST', body: query })
  current.analyticsDiagnostics = validated
  const executedQuery = JSON.parse(JSON.stringify(query))
  const result = await api(current, projectPath(current, '/analytics/query'), { method: 'POST', body: executedQuery })
  current.analyticsResult = { ...result, executedQuery }
  current.notice = `Consulta completada: ${current.analyticsResult.total_rows.toLocaleString('es-DO')} grupos · ${current.analyticsResult.performance.total_ms} ms.`
}

async function saveAnalyticsQuery(current, name, query) {
  const saved = await api(current, projectPath(current, '/analytics/saved-queries'), {
    method: 'POST',
    body: { expected_revision: current.analyticsRevision, name, query },
  })
  const response = await api(current, projectPath(current, '/analytics/catalog'))
  current.analyticsRevision = response.revision
  current.analyticsCatalog = response.catalog
  syncConfigurationRevision(current, saved.revision)
  current.notice = `Consulta «${name}» guardada.`
}

async function deleteAnalyticsQuery(current, queryId) {
  const result = await api(current, projectPath(current, `/analytics/saved-queries/${encodeURIComponent(queryId)}`), {
    method: 'DELETE', body: { expected_revision: current.analyticsRevision },
  })
  const response = await api(current, projectPath(current, '/analytics/catalog'))
  current.analyticsRevision = response.revision
  current.analyticsCatalog = response.catalog
  syncConfigurationRevision(current, result.revision)
  current.notice = 'Consulta guardada eliminada.'
}

const EXECUTION_ACTIVE_STATES = new Set(['pending', 'running', 'cancellation_requested'])

function cancelPipelineForState(current) {
  const execution = current.pipelineExecution
  if (!execution?.execution_id || !EXECUTION_ACTIVE_STATES.has(execution.status) || !current.projectId) return
  void api(current, projectPath(current, `/executions/${encodeURIComponent(execution.execution_id)}/cancel`), { method: 'POST' }).catch(() => {})
}

async function monitorPipelineExecution(current, executionId) {
  let execution = current.pipelineExecution
  while (execution?.execution_id === executionId && EXECUTION_ACTIVE_STATES.has(execution.status)) {
    await new Promise((resolve) => setTimeout(resolve, 350))
    if (state !== current || !current.projectId) return
    execution = await api(current, projectPath(current, `/executions/${encodeURIComponent(executionId)}`))
    if (state !== current || current.projectId !== execution.project_id) return
    current.pipelineExecution = execution
    render(current.container)
  }
  if (state !== current || execution?.execution_id !== executionId) return
  if (execution.status === 'completed') {
    current.sources = (await api(current, projectPath(current, '/sources'))).sources
    current.project = await api(current, projectPath(current))
    await reloadAnalyticsCatalog(current)
    await loadInitialProjectProfile(current)
    const processing = await api(current, projectPath(current, '/pipelines'))
    current.pipelines = processing.pipelines
    current.pipelineDraft = JSON.parse(JSON.stringify(current.pipelines.find((item) => item.pipeline_id === execution.pipeline_id) ?? null))
    syncConfigurationRevision(current, processing.revision)
    current.notice = `Ejecución completada y materializada (${execution.steps_completed} pasos; ${execution.elapsed_seconds.toFixed(2)} s).`
  } else if (execution.status === 'failed' || execution.status === 'cancelled') {
    current.error = execution.error?.message ?? (execution.status === 'cancelled' ? 'Ejecución cancelada antes de publicar el resultado.' : 'La ejecución ETL falló.')
    const processing = await api(current, projectPath(current, '/pipelines'))
    current.pipelines = processing.pipelines
    current.pipelineDraft = JSON.parse(JSON.stringify(current.pipelines.find((item) => item.pipeline_id === execution.pipeline_id) ?? null))
    syncConfigurationRevision(current, processing.revision)
  }
  current.pipelineExecution = execution
  render(current.container)
}

function renderHeading() {
  const heading = element('header', 'consolidation-heading')
  heading.append(
    element('p', 'data-native-eyebrow', 'AREX DATA INTELLIGENCE ENGINE'),
    element('h1', '', 'Consolidación de Datos'),
    element('p', '', 'Carga fuentes empresariales, revisa su estructura y construye un perfil verificable antes de relacionarlas.'),
  )
  return heading
}

function run(current, action, callback) {
  if (current.busy) return
  current.busy = action
  current.error = ''
  current.notice = ''
  render(current.container)
  Promise.resolve()
    .then(() => callback(current))
    .catch((error) => {
      if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo completar la operación.'
    })
    .finally(() => {
      if (state === current) {
        current.busy = ''
        render(current.container)
      }
    })
}

async function loadProject(current, projectId) {
  if (current.projectId && current.projectId !== projectId) cancelPipelineForState(current)
  current.projectId = projectId
  current.project = null
  current.sources = []
  current.relationships = []
  current.pipelines = []
  current.selectedPipelineId = ''
  current.pipelineDraft = null
  current.editingStepId = ''
  current.pipelinePreview = null
  current.pipelineExecution = null
  current.qualityRules = []
  current.qualityReport = null
  current.qualityOffset = 0
  current.analyticsCatalog = null
  current.analyticsRevision = 0
  current.analyticsIndicators = null
  current.selectedAnalyticsIndicatorId = ''
  current.analyticsIndicatorMappings = {}
  current.analyticsIndicatorSearch = ''
  current.analyticsIndicatorCategory = ''
  current.analyticsIndicatorPreview = null
  current.analyticsSubtab = 'explorer'
  current.analyticsQuery = { fact_source_id: null, dimension_ids: [], measure_ids: [], filters: [], sort_by: [], rolling_window: null, offset: 0, limit: 100 }
  current.analyticsResult = null
  current.analyticsDiagnostics = null
  current.analyticsDrillthrough = null
  current.analyticsDrillthroughRequest = null
  resetMdmWorkspace(current)
  current.model = { tables: [], viewport: { x: 0, y: 0, zoom: 1 } }
  current.modelDraft = JSON.parse(JSON.stringify(current.model))
  current.modelRevision = 0
  current.modelCanvasView = {}
  current.modelDirty = false
  current.modelDiagnostics = null
  current.modelAutoBuildStatus = ''
  current.modelAutoBuildError = ''
  current.modelProfiles = {}
  current.selectedModelTableId = ''
  current.selectedModelRelationshipId = ''
  current.selectedSourceId = ''
  current.preview = null
  current.profile = null
  current.initialProfile = null
  current.initialProfileBusy = false
  current.initialProfileError = ''
  current.initialProfileGeneration += 1
  current.automaticReport = null
  current.automaticReportBusy = false
  current.automaticReportError = ''
  current.automaticReportGeneration += 1
  current.loadingSourceId = ''
  if (!projectId) {
    render(current.container)
    return
  }
  render(current.container)
  try {
    const [project, result, relations, modelResult, processing, analytics] = await Promise.all([
      api(current, `/api/v1/consolidation/projects/${encodeURIComponent(projectId)}`),
      api(current, `/api/v1/consolidation/projects/${encodeURIComponent(projectId)}/sources`),
      api(current, `/api/v1/consolidation/projects/${encodeURIComponent(projectId)}/relationships`),
      api(current, `/api/v1/consolidation/projects/${encodeURIComponent(projectId)}/model`),
      api(current, `/api/v1/consolidation/projects/${encodeURIComponent(projectId)}/pipelines`),
      api(current, `/api/v1/consolidation/projects/${encodeURIComponent(projectId)}/analytics/catalog`),
    ])
    if (state !== current || current.projectId !== projectId) return
    current.project = project
    current.sources = result.sources ?? []
    current.relationships = relations.relationships ?? []
    current.model = modelResult.model ?? { tables: [], viewport: { x: 0, y: 0, zoom: 1 } }
    current.modelDraft = JSON.parse(JSON.stringify(current.model))
    current.modelRevision = modelResult.revision ?? 0
    current.processingRevision = processing.revision ?? current.modelRevision
    current.pipelines = processing.pipelines ?? []
    const activeExecutionPipeline = current.pipelines.find((pipeline) => (
      pipeline.last_execution?.pipeline_id === pipeline.pipeline_id
      && EXECUTION_ACTIVE_STATES.has(pipeline.last_execution.status)
    ))
    const initialPipeline = activeExecutionPipeline ?? current.pipelines[0]
    current.selectedPipelineId = initialPipeline?.pipeline_id ?? ''
    current.pipelineDraft = initialPipeline ? JSON.parse(JSON.stringify(initialPipeline)) : null
    current.pipelineExecution = current.pipelineDraft?.last_execution ?? null
    current.qualityRules = processing.quality_rules ?? []
    current.analyticsCatalog = analytics.catalog
    current.analyticsRevision = analytics.revision ?? processing.revision ?? 0
    current.analyticsQuery.fact_source_id = null
    current.analyticsQuery.measure_ids = []
    current.analyticsQuery.dimension_ids = []
    current.analyticsQuery.filters = []
    current.analyticsQuery.rolling_window = null
    current.analyticsResult = null
    current.analyticsDiagnostics = null
    current.analyticsDrillthrough = null
    current.analyticsDrillthroughRequest = null
    current.qualitySourceId = current.sources[0]?.source_id ?? ''
    current.modelDirty = false
    current.selectedSourceId = current.sources[0]?.source_id ?? ''
    render(current.container)
    await ensureAutomaticModel(current)
    if (current.pipelineExecution?.execution_id && EXECUTION_ACTIVE_STATES.has(current.pipelineExecution.status)) {
      void monitorPipelineExecution(current, current.pipelineExecution.execution_id).catch((error) => {
        if (state === current) { current.error = error.message; render(current.container) }
      })
    }
    if (current.selectedSourceId) await loadSource(current, current.selectedSourceId)
    if (current.sources.length) await loadInitialProjectProfile(current)
  } catch (error) {
    if (state === current) {
      current.error = error instanceof Error ? error.message : 'No se pudo abrir el proyecto.'
      render(current.container)
    }
  }
}

async function refreshProjects(current) {
  current.initialized = true
  try {
    const response = await api(current, '/api/v1/consolidation/projects')
    if (state !== current) return
    current.projects = response.projects ?? []
    const selected = current.projects.some((project) => project.project_id === current.projectId)
      ? current.projectId
      : current.projects[0]?.project_id ?? ''
    if (selected) await loadProject(current, selected)
    else render(current.container)
  } catch (error) {
    if (state === current) {
      current.error = error instanceof Error ? error.message : 'No se pudieron cargar los proyectos.'
      render(current.container)
    }
  }
}

function openAssistantCopy({ project, plan_id }) {
  const current = state
  const sameProject = () => state === current && current.container &&
    JSON.stringify(project) === JSON.stringify(projectView(current).project)
  if (!sameProject() || current.busy) return
  if (current.modelDirty) {
    current.error = 'Conserva o descarta primero tus cambios del Modelador antes de abrir otro proyecto.'
    render(current.container)
    return
  }
  run(current, 'assistant-copy', async () => {
    const copy = await api(current, '/api/v1/arex/project-drafts', {
      method: 'POST', body: { company_id: current.companyId, project, plan_id, approve_copy: true },
    })
    if (!sameProject()) return
    current.projects = [copy, ...current.projects.filter(item => item.project_id !== copy.project_id)]
    current.tab = 'model'
    await loadProject(current, copy.project_id)
    if (current !== state || current.project?.project_id !== copy.project_id) return
    if (current.modelRevision === 1) {
      current.modelDraft = arrangeModel(current.modelDraft, 'star', current.sources, current.relationships)
      current.modelDirty = JSON.stringify(current.modelDraft) !== JSON.stringify(current.model)
    }
    current.notice = 'Copia temporal abierta. Puedes editar el modelo y volver al proyecto de origen desde el selector.'
  })
}

function projectChooser(current) {
  const panel = element('section', 'data-native-card consolidation-project-panel')
  const title = element('div', 'consolidation-project-copy')
  title.append(
    element('span', 'consolidation-kicker', 'PROYECTO ACTIVO'),
    element('strong', '', current.project?.name ?? 'Sin proyecto seleccionado'),
    element('small', '', current.project
      ? `${current.project.source_count} fuentes · ${current.project.storage_mode === 'persistent' ? 'persistente' : 'borrador temporal'}`
      : 'Crea un proyecto para comenzar.'),
  )
  const projectSelect = selectInput('project_id', [
    { value: '', label: 'Selecciona un proyecto' },
    ...current.projects.map((project) => ({ value: project.project_id, label: project.name })),
  ], current.projectId)
  projectSelect.setAttribute('aria-label', 'Proyecto de consolidación')
  projectSelect.disabled = current.busy === 'assistant-copy'
  projectSelect.addEventListener('change', () => {
    current.error = ''
    void loadProject(current, projectSelect.value)
  })
  const addButton = button(current.showProjectForm ? 'Cancelar' : 'Nuevo proyecto', 'data-native-button data-native-button--outline', () => {
    current.showProjectForm = !current.showProjectForm
    current.error = ''
    render(current.container)
  })
  addButton.disabled = Boolean(current.busy)
  panel.append(title, projectSelect)
  if (current.project?.storage_mode !== 'persistent' && current.project) {
    panel.append(button(current.busy === 'save-project' ? 'Guardando…' : 'Guardar proyecto', 'data-native-button data-native-button--outline', () => run(current, 'save-project', async () => {
      await saveModelDraft(current)
      current.project = await api(current, `${projectPath(current)}/save`, { method: 'POST' })
      current.projects = current.projects.map((project) => project.project_id === current.projectId ? current.project : project)
      const [sourceResult, relationshipResult] = await Promise.all([
        api(current, projectPath(current, '/sources')),
        api(current, projectPath(current, '/relationships')),
      ])
      current.sources = sourceResult.sources ?? []
      current.relationships = relationshipResult.relationships ?? []
      await reloadAnalyticsCatalog(current)
      await refreshModelConfiguration(current)
      current.notice = 'Proyecto guardado en PostgreSQL con snapshots propios; ya no depende de la sesión temporal de Datos Lineal.'
    }), { disabled: Boolean(current.busy) }))
  }
  panel.append(addButton, previewToggle(current, () => render(current.container)))
  if (current.project && current.project.expires_in_seconds > 0) {
    panel.append(element('span', 'consolidation-expiry', `Temporal · ${Math.ceil(current.project.expires_in_seconds / 60)} min`))
  }
  return panel
}

function projectForm(current) {
  const form = element('form', 'data-native-card consolidation-create-form')
  form.append(element('h2', '', 'Crear proyecto de consolidación'))
  const name = textInput({ name: 'name', placeholder: 'Ej. Consolidación comercial 2026', required: true, maxLength: 120 })
  const description = textInput({ name: 'description', placeholder: 'Descripción opcional', maxLength: 500 })
  form.append(field('Nombre del proyecto', name), field('Descripción', description))
  const actions = element('div', 'consolidation-actions')
  const submitProject = (event) => {
    event?.preventDefault()
    const payload = { name: name.value.trim(), description: description.value.trim() }
    if (!payload.name) return
    run(current, 'create-project', async () => {
      const project = await api(current, '/api/v1/consolidation/projects', { method: 'POST', body: payload })
      current.projects = [project, ...current.projects]
      current.showProjectForm = false
      current.notice = 'Proyecto creado. Recuerda que este borrador vence y no sobrevive al reinicio del servidor.'
      await loadProject(current, project.project_id)
    })
  }
  const create = button(current.busy === 'create-project' ? 'Creando…' : 'Crear proyecto', 'data-native-button', null, { type: 'submit' })
  create.disabled = Boolean(current.busy)
  actions.append(create)
  form.append(actions)
  form.addEventListener('submit', submitProject)
  return form
}

function tabBar(current) {
  const nav = element('nav', 'consolidation-tabs')
  nav.setAttribute('role', 'tablist')
  nav.setAttribute('aria-label', 'Pestañas de Consolidación de Datos')
  for (const [id, label, active] of tabs) {
    const tab = button(label, `consolidation-tab${current.tab === id ? ' consolidation-tab--active' : ''}`, () => {
      current.tab = id
      current.error = ''
      current.notice = ''
      if (id === 'profile' && current.selectedSourceId && !current.profile) {
        void loadSource(current, current.selectedSourceId)
      }
      if (id === 'mdm' && current.project) {
        current.mdmSubtab = 'summary'
        if (current.project.storage_mode === 'persistent') {
          run(current, 'load-mdm', async () => reloadMdmDomains(current))
        } else render(current.container)
        return
      }
      if (id === 'saved') {
        run(current, 'load-saved-models', async () => reloadSavedModels(current, 0))
        return
      }
      if (id === 'analytics' && current.project) {
        run(current, 'load-analytics-catalog', async () => {
          const response = await api(current, projectPath(current, '/analytics/catalog'))
          if (state !== current) return
          current.analyticsCatalog = response.catalog
          current.analyticsRevision = response.revision
          syncConfigurationRevision(current, response.revision)
        })
        return
      }
      if (id === 'model' && current.project) {
        void refreshModelConfiguration(current, { preserveDraft: true })
          .then(() => render(current.container))
          .catch((error) => {
            if (state === current) current.error = error instanceof Error ? error.message : 'No se pudo actualizar la revisión del modelo.'
            render(current.container)
          })
      } else render(current.container)
    }, { disabled: !active || Boolean(current.busy) })
    tab.setAttribute('role', 'tab')
    tab.setAttribute('aria-selected', String(current.tab === id))
    if (!active) tab.title = 'Disponible en una fase posterior.'
    nav.append(tab)
  }
  return nav
}

function summaryMetric(label, value, note = '') {
  const card = element('article', 'consolidation-metric')
  card.append(element('span', '', label), element('strong', '', value), element('small', '', note))
  return card
}

function compactInitialProfile(response) {
  return (response.sources ?? []).map((source) => ({
    source_id: source.source_id,
    logical_name: source.logical_name,
    row_count: source.row_count,
    column_count: source.column_count,
    columns: (source.columns ?? []).map((column) => ({
      name: column.name,
      data_type: column.data_type,
      suggested_type: column.suggested_type,
      semantic_type: column.semantic_type,
      null_count: column.null_count,
      null_percentage: column.null_percentage,
      unique_values: column.unique_values,
      cardinality: column.cardinality,
      primary_key_candidate: column.primary_key_candidate,
      foreign_key_candidate: column.foreign_key_candidate,
    })),
  }))
}

function initialProfileSourceSignature(sources) {
  return JSON.stringify(sources.map((source) => ({
    source_id: source.source_id,
    version: source.version,
    rows: source.rows,
    columns: source.columns,
  })))
}

async function loadInitialProjectProfile(current) {
  if (!current.projectId || !current.sources.length) {
    current.initialProfile = null
    current.initialProfileError = ''
    current.initialProfileBusy = false
    current.automaticReport = null
    current.automaticReportError = ''
    current.automaticReportBusy = false
    current.automaticReportGeneration += 1
    return
  }
  const projectId = current.projectId
  const sourceSignature = initialProfileSourceSignature(current.sources)
  const generation = ++current.initialProfileGeneration
  current.automaticReport = null
  current.automaticReportError = ''
  current.automaticReportBusy = false
  current.automaticReportGeneration += 1
  current.initialProfileBusy = true
  current.initialProfileError = ''
  render(current.container)
  try {
    const response = await api(current, projectPath(current, '/profile'), { method: 'POST' })
    if (state !== current || current.projectId !== projectId || generation !== current.initialProfileGeneration) return
    if (sourceSignature !== initialProfileSourceSignature(current.sources)) {
      current.initialProfile = null
      current.initialProfileError = 'Las fuentes cambiaron durante el análisis. Actualiza el diagnóstico para usar la revisión vigente.'
      return
    }
    current.initialProfile = compactInitialProfile(response)
    void loadAutomaticReport(current, sourceSignature)
  } catch (error) {
    if (state === current && current.projectId === projectId && generation === current.initialProfileGeneration) {
      current.initialProfile = null
      current.initialProfileError = error instanceof Error ? error.message : 'No se pudo perfilar el proyecto.'
    }
  } finally {
    if (state === current && current.projectId === projectId && generation === current.initialProfileGeneration) {
      current.initialProfileBusy = false
      render(current.container)
    }
  }
}

async function loadAutomaticReport(current, expectedSourceSignature = initialProfileSourceSignature(current.sources)) {
  if (!current.projectId || !current.sources.length) return
  const projectId = current.projectId
  const revision = current.analyticsRevision
  const generation = ++current.automaticReportGeneration
  current.automaticReport = null
  current.automaticReportError = ''
  current.automaticReportBusy = true
  render(current.container)
  try {
    const report = await api(current, projectPath(current, '/analytics/auto-report'), { method: 'POST' })
    if (state !== current || current.projectId !== projectId || generation !== current.automaticReportGeneration) return
    if (expectedSourceSignature !== initialProfileSourceSignature(current.sources)
        || (revision !== null && revision !== undefined && report.revision !== revision)
        || (current.analyticsRevision !== revision)) {
      current.automaticReportError = 'El proyecto cambió durante el análisis automático; vuelve a actualizar el diagnóstico.'
      return
    }
    current.automaticReport = report
  } catch (error) {
    if (state === current && current.projectId === projectId && generation === current.automaticReportGeneration) {
      current.automaticReportError = error instanceof Error ? error.message : 'No se pudo construir el informe automático.'
    }
  } finally {
    if (state === current && current.projectId === projectId && generation === current.automaticReportGeneration) {
      current.automaticReportBusy = false
      render(current.container)
    }
  }
}

function renderInitialProjectProfile(current) {
  const panel = element('section', 'data-native-card consolidation-initial-profile')
  const heading = element('div', 'consolidation-section-heading')
  heading.append(element('h3', '', 'Diagnóstico inicial de fuentes'))
  heading.append(button(current.initialProfileBusy ? 'Perfilando…' : 'Actualizar diagnóstico',
    'data-native-button data-native-button--outline', () => void loadInitialProjectProfile(current),
    { disabled: current.initialProfileBusy || !current.sources.length || Boolean(current.busy) }))
  panel.append(heading)
  panel.append(element('p', 'consolidation-note',
    'Perfilado local de estructura y calidad. No modifica datos, confirma relaciones ni crea indicadores. Los valores de muestra no se muestran aquí.'))
  if (current.initialProfileBusy) {
    panel.append(feedback('info', 'Analizando las fuentes del proyecto…'))
    return panel
  }
  if (current.initialProfileError) {
    panel.append(feedback('warning', `No se completó el diagnóstico inicial: ${current.initialProfileError}`))
    return panel
  }
  if (!current.initialProfile) {
    panel.append(feedback('info', current.sources.length
      ? 'El diagnóstico se calculará para todas las fuentes disponibles.'
      : 'Agrega fuentes para generar un diagnóstico inicial.'))
    return panel
  }
  const count = current.initialProfile.length
  panel.append(element('p', 'consolidation-initial-profile-count',
    `${count} fuente${count === 1 ? '' : 's'} perfilada${count === 1 ? '' : 's'} en este proyecto.`))
  for (const source of current.initialProfile) {
    const card = element('article', 'consolidation-initial-profile-source')
    const sourceHeading = element('div', 'consolidation-section-heading')
    sourceHeading.append(element('strong', '', source.logical_name),
      element('small', '', `${source.row_count.toLocaleString('es-DO')} registros · ${source.column_count} columnas`))
    card.append(sourceHeading)
    const columns = source.columns
    const nullColumns = columns.filter((column) => column.null_count > 0).length
    const keyCandidates = columns.filter((column) => column.primary_key_candidate || column.foreign_key_candidate).length
    const metrics = element('div', 'consolidation-initial-profile-metrics')
    metrics.append(
      summaryMetric('Campos con nulos', String(nullColumns), 'Columnas que requieren revisión'),
      summaryMetric('Candidatos de clave', String(keyCandidates), 'Hipótesis, no relaciones confirmadas'),
    )
    card.append(metrics)
    const visibleColumns = columns.slice(0, 40)
    const columnRows = visibleColumns.map((column) => ({
      Columna: column.name,
      'Tipo detectado': column.data_type,
      'Significado sugerido': column.semantic_type || column.suggested_type || 'Sin sugerencia',
      Nulos: `${column.null_count} (${column.null_percentage}%)`,
      Únicos: column.unique_values,
      Cardinalidad: column.cardinality,
      'Clave candidata': column.primary_key_candidate ? 'Posible primaria' : column.foreign_key_candidate ? 'Posible foránea' : '—',
    }))
    card.append(dataTable(
      ['Columna', 'Tipo detectado', 'Significado sugerido', 'Nulos', 'Únicos', 'Cardinalidad', 'Clave candidata'],
      columnRows,
      { wrapperClassName: 'native-table-wrap consolidation-initial-profile-table' },
    ))
    if (columns.length > visibleColumns.length) {
      card.append(element('small', 'consolidation-initial-profile-more',
        `Se muestran ${visibleColumns.length} de ${columns.length} columnas; el perfil completo está disponible en Perfilado de Datos.`))
    }
    panel.append(card)
  }
  return panel
}

function renderAutomaticReport(current) {
  const panel = element('section', 'data-native-card consolidation-automatic-report')
  const heading = element('div', 'consolidation-section-heading')
  heading.append(element('h3', '', 'Informe automático · borrador'))
  heading.append(button(current.automaticReportBusy ? 'Analizando…' : 'Actualizar informe',
    'data-native-button data-native-button--outline', () => void loadAutomaticReport(current),
    { disabled: current.automaticReportBusy || !current.sources.length || Boolean(current.busy) }))
  panel.append(heading)
  panel.append(element('p', 'consolidation-note',
    'AREX busca medidas y dimensiones con evidencia local, usa relaciones confirmadas que vuelve a validar y ejecuta el motor analítico. El borrador no cambia el catálogo ni publica o guarda resultados automáticamente.'))
  if (current.automaticReportBusy) {
    panel.append(feedback('info', 'Buscando indicadores compatibles y calculando el borrador…'))
    return panel
  }
  if (current.automaticReportError) {
    panel.append(feedback('warning', current.automaticReportError))
    return panel
  }
  if (!current.automaticReport) {
    panel.append(feedback('info', current.sources.length
      ? 'El informe automático se prepara al perfilar las fuentes del proyecto.'
      : 'Agrega fuentes para buscar KPIs compatibles.'))
    return panel
  }
  const report = current.automaticReport
  panel.append(element('p', 'consolidation-initial-profile-count',
    `${report.widgets.length} visualizaciones · revisión ${report.revision} · ${report.rows_profiled.toLocaleString('es-DO')} filas perfiladas.`))
  panel.append(feedback(report.status === 'ready' ? 'info' : 'warning', report.disclaimer))
  if (report.patterns?.length) {
    const patterns = element('section', 'consolidation-automatic-patterns')
    patterns.append(element('h4', '', 'Patrones cuantitativos observados'))
    const list = element('ul', '')
    for (const pattern of report.patterns) {
      list.append(element('li', '', `${pattern.source_name} · ${pattern.dimension_name}: ${pattern.category} presenta el mayor valor agregado observado de ${pattern.value}${pattern.unit ? ` ${pattern.unit}` : ''} en ${pattern.measure_name}.`))
    }
    patterns.append(list)
    panel.append(patterns)
  }
  if (!report.widgets.length) {
    panel.append(feedback('warning', 'No se encontró un KPI inequívoco para calcular automáticamente. Revisa las sugerencias y los motivos de exclusión antes de definir medidas.'))
  }
  for (const widget of report.widgets) {
    const card = element('article', 'consolidation-automatic-widget')
    const widgetHeading = element('div', 'consolidation-section-heading')
    const dimensionSource = widget.dimension_source_name && widget.dimension_source_id !== widget.source_id
      ? ` · dimensión desde ${widget.dimension_source_name}` : ''
    widgetHeading.append(element('strong', '', widget.title),
      element('small', '', `${widget.source_name}${dimensionSource} · borrador no certificado`))
    card.append(widgetHeading)
    card.append(renderDashboardAnalyticsResult(widget.result, report.catalog, widget.query))
    for (const warning of widget.warnings ?? []) card.append(element('small', 'consolidation-automatic-warning', warning))
    panel.append(card)
  }
  if (report.quality_signals?.length) {
    const signals = element('details', 'consolidation-automatic-details')
    signals.append(element('summary', '', `Señales de calidad detectadas (${report.quality_signals.length})`))
    const list = element('ul', '')
    for (const signal of report.quality_signals) {
      list.append(element('li', '', `${signal.source_name} · ${signal.column}: ${signal.count.toLocaleString('es-DO')} valores faltantes (${signal.percentage}%).`))
    }
    signals.append(list)
    panel.append(signals)
  }
  if (report.excluded?.length) {
    const excluded = element('details', 'consolidation-automatic-details')
    excluded.append(element('summary', '', `Indicadores o agrupaciones que requieren revisión (${report.excluded.length})`))
    const list = element('ul', '')
    for (const item of report.excluded) {
      const location = [item.source_name, item.column].filter(Boolean).join(' · ')
      list.append(element('li', '', `${location ? `${location}: ` : ''}${item.reason}`))
    }
    excluded.append(list)
    panel.append(excluded)
  }
  return panel
}

function renderSummary(current) {
  const section = element('section', 'consolidation-panel')
  section.append(element('h2', '', 'Estado del proyecto'))
  if (!current.project) {
    const empty = element('div', 'data-native-empty')
    empty.append(
      element('span', 'data-native-empty-icon', '▤'),
      element('h2', '', 'Inicia una consolidación'),
      element('p', '', 'Crea un proyecto temporal para añadir archivos, seleccionar hojas y revisar perfiles reales.'),
    )
    section.append(empty)
    return section
  }
  const sourceCount = current.sources.length
  const fileNames = new Set(current.sources.filter((source) => source.source_kind === 'upload').map((source) => source.filename))
  const sheetCount = current.sources.filter((source) => source.sheet).length
  const totalRows = current.sources.reduce((total, source) => total + source.rows, 0)
  const totalColumns = current.sources.reduce((total, source) => total + source.columns.length, 0)
  const confirmedRelations = current.relationships.filter((relationship) => relationship.status === 'confirmed').length
  const pendingRelations = current.relationships.filter((relationship) => relationship.status === 'proposed').length
  const metrics = element('div', 'consolidation-metrics')
  metrics.append(
    summaryMetric('Archivos cargados', String(fileNames.size), 'Archivos de fuentes cargadas'),
    summaryMetric('Hojas seleccionadas', String(sheetCount), 'Cada hoja se trata como fuente'),
    summaryMetric('Tablas disponibles', String(sourceCount), 'Incluye fuentes de Datos Lineal'),
    summaryMetric('Registros', totalRows.toLocaleString('es-DO'), 'Suma de filas por fuente, no un consolidado'),
    summaryMetric('Columnas', totalColumns.toLocaleString('es-DO'), 'Total de campos en las fuentes'),
    summaryMetric('Relaciones confirmadas', String(confirmedRelations), `${pendingRelations} pendientes de revisión`),
    summaryMetric('Calidad', 'Sin evaluar', 'El perfilado no sustituye la validación del modelo'),
    summaryMetric('Almacenamiento', current.project.storage_mode === 'persistent' ? 'Persistente' : 'Temporal', current.project.storage_mode === 'persistent' ? `Proyecto · versión ${current.project.version}` : 'Proyecto temporal; el modelo no está publicado'),
  )
  section.append(metrics)
  const actions = element('div', 'consolidation-actions')
  actions.append(
    button('Agregar fuentes', 'data-native-button', () => { current.tab = 'sources'; render(current.container) }),
    button('Detectar relaciones', 'data-native-button data-native-button--outline', () => detectRelationships(current), { disabled: current.sources.length < 2 || Boolean(current.busy) }),
    button('Perfilado de datos', 'data-native-button data-native-button--outline', () => {
      current.tab = 'profile'
      if (current.selectedSourceId) void loadSource(current, current.selectedSourceId)
      render(current.container)
    }, { disabled: !sourceCount }),
  )
  section.append(actions)
  section.append(renderInitialProjectProfile(current))
  section.append(renderAutomaticReport(current))
  section.append(feedback('info', current.project.storage_mode === 'persistent'
    ? 'Fuentes guardadas en snapshots PostgreSQL privados; los vínculos a Datos Lineal ya no dependen de la sesión temporal original.'
    : 'Borrador temporal: los archivos y perfiles viven en memoria y se pierden al reiniciar o al vencer la sesión; usa Guardar proyecto para crear snapshots persistentes.'))
  return section
}

function baseName(filename) {
  return filename.replace(/\.[^.]+$/, '')
}

function buildFileConfigurations(current, files, inspected) {
  current.files = files
  current.inspected = inspected
  current.fileConfigs = inspected.flatMap((item) => {
    if (!item.sheets.length) {
      return [{
        fileIndex: item.file_index,
        sheet: null,
        logicalName: baseName(item.filename),
        headerRow: 1,
        skipFooter: 0,
        delimiter: '',
        encoding: 'utf-8-sig',
        selected: true,
      }]
    }
    return item.sheets.map((sheet) => ({
      fileIndex: item.file_index,
      sheet,
      logicalName: `${baseName(item.filename)} · ${sheet}`,
      headerRow: 1,
      skipFooter: 0,
      delimiter: '',
      encoding: 'utf-8-sig',
      selected: true,
    }))
  })
}

function inspectSelectedFiles(current, files) {
  if (!files.length) {
    current.files = []
    current.fileConfigs = []
    current.inspected = []
    render(current.container)
    return
  }
  const total = files.reduce((sum, file) => sum + file.size, 0)
  if (files.length > MAX_FILES || files.some((file) => file.size > MAX_FILE_BYTES) || total > MAX_TOTAL_BYTES) {
    current.error = `Selecciona hasta ${MAX_FILES} archivos, máximo 20 MiB por archivo y 50 MiB combinados.`
    current.files = []
    current.fileConfigs = []
    render(current.container)
    return
  }
  current.error = ''
  run(current, 'inspect', async () => {
    const body = new FormData()
    files.forEach((file) => body.append('files', file, file.name))
    const result = await api(current, `${projectPath(current)}/sources/inspect`, { method: 'POST', body })
    buildFileConfigurations(current, files, result.files ?? [])
  })
}

function configField(label, input, className = 'consolidation-config-field') {
  const wrapper = element('label', className)
  wrapper.append(element('span', '', label), input)
  return wrapper
}

function renderFileConfigurations(current) {
  if (!current.fileConfigs.length) return null
  const section = element('section', 'data-native-card consolidation-file-config')
  const heading = element('div', 'consolidation-section-heading')
  heading.append(
    element('h3', '', 'Selecciona fuentes y hojas'),
    element('small', '', `${current.fileConfigs.filter((item) => item.selected).length} seleccionadas`),
  )
  section.append(heading)
  for (const file of current.inspected) {
    const configs = current.fileConfigs.filter((item) => item.fileIndex === file.file_index)
    const fileGroup = element('section', 'consolidation-file-group')
    const fileTitle = element('div', 'consolidation-file-title')
    fileTitle.append(element('strong', '', file.filename), element('small', '', `${(file.size_bytes / 1024).toFixed(1)} KiB · ${file.format.toUpperCase()}`))
    fileGroup.append(fileTitle)
    for (const config of configs) {
      const row = element('div', 'consolidation-sheet-row')
      const select = document.createElement('input')
      select.type = 'checkbox'
      select.checked = config.selected
      select.setAttribute('aria-label', `Seleccionar ${config.logicalName}`)
      select.addEventListener('change', () => { config.selected = select.checked })
      const sheetLabel = element('label', 'consolidation-sheet-label')
      sheetLabel.append(select, element('strong', '', config.sheet ?? 'CSV · una tabla'))
      row.append(sheetLabel)
      const logicalName = textInput({ name: `logical-${config.fileIndex}-${config.sheet ?? 'csv'}`, value: config.logicalName, maxLength: 120 })
      logicalName.addEventListener('input', () => { config.logicalName = logicalName.value })
      row.append(configField('Nombre lógico', logicalName))
      const headerRow = textInput({ name: `header-${config.fileIndex}-${config.sheet ?? 'csv'}`, type: 'number', value: config.headerRow, min: 1, max: 50 })
      headerRow.addEventListener('input', () => { config.headerRow = Number(headerRow.value) || 1 })
      row.append(configField('Fila de encabezado', headerRow))
      const skipFooter = textInput({ name: `footer-${config.fileIndex}-${config.sheet ?? 'csv'}`, type: 'number', value: config.skipFooter, min: 0, max: 10000 })
      skipFooter.addEventListener('input', () => { config.skipFooter = Number(skipFooter.value) || 0 })
      row.append(configField('Ignorar filas finales', skipFooter))
      if (file.format === 'csv') {
        const delimiter = textInput({ name: 'delimiter', value: config.delimiter, placeholder: 'Auto', maxLength: 1 })
        delimiter.setAttribute('aria-label', 'Delimitador CSV; vacío para autodetectar')
        delimiter.addEventListener('input', () => { config.delimiter = delimiter.value })
        row.append(configField('Delimitador', delimiter))
        const encoding = selectInput('encoding', [
          { value: 'utf-8-sig', label: 'UTF-8' },
          { value: 'utf-8', label: 'UTF-8 sin BOM' },
          { value: 'latin-1', label: 'Latin-1' },
          { value: 'cp1252', label: 'Windows-1252' },
        ], config.encoding)
        encoding.addEventListener('change', () => { config.encoding = encoding.value })
        row.append(configField('Codificación', encoding))
      }
      fileGroup.append(row)
    }
    if (configs.length > 1) {
      fileGroup.append(button('Seleccionar todas las hojas', 'data-native-button data-native-button--outline consolidation-select-all', () => {
        const next = configs.some((item) => !item.selected)
        configs.forEach((item) => { item.selected = next })
        render(current.container)
      }))
    }
    section.append(fileGroup)
  }
  const selectedCount = current.fileConfigs.filter((item) => item.selected).length
  section.append(button(
    current.busy === 'add-files' ? 'Procesando…' : 'Agregar fuentes seleccionadas',
    'data-native-button',
    () => addSelectedSources(current),
    { disabled: Boolean(current.busy) || !selectedCount },
  ))
  return section
}

function addSelectedSources(current) {
  const chosen = current.fileConfigs.filter((item) => item.selected)
  if (!chosen.length) return
  const usedIndexes = [...new Set(chosen.map((item) => item.fileIndex))]
  const remap = new Map(usedIndexes.map((fileIndex, index) => [fileIndex, index]))
  const selections = chosen.map((item) => ({
    file_index: remap.get(item.fileIndex),
    sheet: item.sheet,
    logical_name: item.logicalName.trim(),
    header_row: item.headerRow,
    skip_footer: item.skipFooter,
    delimiter: item.delimiter || null,
    encoding: item.encoding,
  }))
  const body = new FormData()
  usedIndexes.forEach((index) => body.append('files', current.files[index], current.files[index].name))
  body.append('selections', JSON.stringify(selections))
  run(current, 'add-files', async () => {
    const response = await api(current, `${projectPath(current)}/sources`, { method: 'POST', body })
    current.files = []
    current.fileConfigs = []
    current.inspected = []
    const added = response.sources ?? []
    current.sources = [...current.sources, ...added]
    current.project = await api(current, `/api/v1/consolidation/projects/${encodeURIComponent(current.projectId)}`)
    await reloadAnalyticsCatalog(current)
    await ensureAutomaticModel(current)
    current.selectedSourceId = added[0]?.source_id ?? current.selectedSourceId
    current.notice = `${added.length} fuente(s) agregada(s). Los datos originales no se modificaron.`
    if (current.selectedSourceId) await loadSource(current, current.selectedSourceId)
    await loadInitialProjectProfile(current)
  })
}

function uploadCard(current) {
  const card = element('section', 'data-native-card consolidation-upload-card')
  const label = element('label', 'data-native-file consolidation-upload-target')
  const input = document.createElement('input')
  input.type = 'file'
  input.multiple = true
  input.accept = '.xlsx,.xlsm,.csv'
  input.className = 'data-native-file-input'
  input.setAttribute('aria-label', 'Seleccionar archivos Excel o CSV')
  input.addEventListener('change', () => inspectSelectedFiles(current, [...input.files]))
  label.append(
    element('span', 'data-native-file-mark', '＋'),
    element('span', 'data-native-file-copy', ''),
    input,
  )
  const copy = label.querySelector('.data-native-file-copy')
  copy.append(element('strong', '', 'Selecciona o arrastra archivos Excel y CSV'), element('small', '', 'XLSX, XLSM y CSV · hasta 10 archivos por operación'))
  label.addEventListener('dragover', (event) => { event.preventDefault(); label.classList.add('consolidation-upload-target--over') })
  label.addEventListener('dragleave', () => label.classList.remove('consolidation-upload-target--over'))
  label.addEventListener('drop', (event) => {
    event.preventDefault()
    label.classList.remove('consolidation-upload-target--over')
    inspectSelectedFiles(current, [...(event.dataTransfer?.files ?? [])])
  })
  if (current.busy === 'inspect') card.append(feedback('info', 'Inspeccionando archivos y hojas…'))
  card.append(label)
  card.append(element('p', 'data-native-privacy', 'El servidor lee archivos como datos; no ejecuta macros. La carga es temporal y está limitada por tamaño y memoria.'))
  const configs = renderFileConfigurations(current)
  if (configs) card.append(configs)
  return card
}

async function loadLinealSources(current) {
  if (!current.project) return
  current.linealSources = await api(current, `${projectPath(current)}/sources/data-lineal`)
}

function importLinealSource(current, source, logicalName, version) {
  run(current, 'import-lineal', async () => {
    const result = await api(current, `${projectPath(current)}/sources/from-dataset`, {
      method: 'POST',
      body: { dataset_id: source.dataset_id, logical_name: logicalName.trim(), version },
    })
    current.sources = [...current.sources, result]
    current.selectedSourceId = result.source_id
    current.project = await api(current, `/api/v1/consolidation/projects/${encodeURIComponent(current.projectId)}`)
    await reloadAnalyticsCatalog(current)
    await ensureAutomaticModel(current)
    current.notice = `Se vinculó ${source.filename} como versión ${version}; su DataFrame no se copió.`
    await loadSource(current, result.source_id)
    await loadInitialProjectProfile(current)
  })
}

function linealSourcesPanel(current) {
  const panel = element('section', 'data-native-card consolidation-lineal-card')
  const header = element('div', 'consolidation-section-heading')
  header.append(element('h3', '', 'Fuentes existentes en Datos Lineal'))
  header.append(button(
    current.busy === 'lineal' ? 'Cargando…' : 'Actualizar lista',
    'data-native-button data-native-button--outline',
    () => run(current, 'lineal', async () => { await loadLinealSources(current) }),
    { disabled: Boolean(current.busy) },
  ))
  panel.append(header)
  if (current.linealSources === null) {
    panel.append(element('p', 'consolidation-note', 'La lista solo incluye fuentes accesibles para el usuario y la empresa activos.'))
    return panel
  }
  const sources = current.linealSources.sources ?? []
  if (!sources.length) {
    panel.append(element('p', 'consolidation-note', 'No hay fuentes temporales disponibles en Datos Lineal para este contexto.'))
    return panel
  }
  for (const source of sources) {
    const row = element('article', 'consolidation-lineal-row')
    const description = element('div', 'consolidation-lineal-description')
    description.append(element('strong', '', source.filename), element('small', '', `${source.rows.toLocaleString('es-DO')} filas · ${source.columns.length} columnas`))
    const logical = textInput({ name: `lineal-name-${source.dataset_id}`, value: baseName(source.filename), maxLength: 120 })
    const choices = source.has_original
      ? [{ value: 'transformed', label: 'Versión transformada' }, { value: 'original', label: 'Versión original' }]
      : [{ value: 'transformed', label: 'Versión actual' }]
    const version = selectInput(`lineal-version-${source.dataset_id}`, choices, 'transformed')
    row.append(description, configField('Nombre lógico', logical), configField('Versión', version))
    row.append(button('Vincular', 'data-native-button data-native-button--outline', () => importLinealSource(current, source, logical.value, version.value), {
      disabled: Boolean(current.busy),
    }))
    panel.append(row)
  }
  return panel
}

async function loadSource(current, sourceId) {
  if (!sourceId || !current.projectId) return
  if (current.loadingSourceId === sourceId) return
  current.selectedSourceId = sourceId
  current.loadingSourceId = sourceId
  render(current.container)
  const path = `${projectPath(current)}/sources/${encodeURIComponent(sourceId)}`
  try {
    const [preview, profile] = await Promise.all([
      api(current, `${path}/preview?page=1&page_size=${PAGE_SIZE}`),
      api(current, `${path}/profile`),
    ])
    if (state !== current || current.selectedSourceId !== sourceId) return
    current.preview = preview
    current.profile = profile
    render(current.container)
  } catch (error) {
    if (state === current) {
      current.loadingSourceId = ''
      current.error = error instanceof Error ? error.message : 'No se pudo consultar la fuente.'
      current.preview = null
      current.profile = null
      render(current.container)
    }
  } finally {
    if (current.loadingSourceId === sourceId) current.loadingSourceId = ''
  }
}

function sourceList(current) {
  const panel = element('section', 'data-native-card consolidation-source-list')
  const header = element('div', 'consolidation-section-heading')
  header.append(element('h3', '', 'Fuentes del proyecto'), element('small', '', `${current.sources.length} disponibles`))
  panel.append(header)
  if (!current.sources.length) {
    panel.append(element('p', 'consolidation-note', 'Aún no se han agregado fuentes a este proyecto.'))
    return panel
  }
  for (const source of current.sources) {
    const row = element('article', `consolidation-source-row${current.selectedSourceId === source.source_id ? ' consolidation-source-row--active' : ''}`)
    const details = element('div', 'consolidation-source-copy')
    details.append(
      element('strong', '', source.logical_name),
      element('small', '', `${source.filename}${source.sheet ? ` · ${source.sheet}` : ''} · ${source.rows.toLocaleString('es-DO')} filas · ${source.columns.length} columnas`),
    )
    const actions = element('div', 'consolidation-source-actions')
    actions.append(
      button('Previsualizar', 'data-native-button data-native-button--outline', () => {
        current.selectedSourceId = source.source_id
        void loadSource(current, source.source_id)
      }, { disabled: Boolean(current.busy) }),
      button('Quitar', 'data-native-button data-native-button--danger', () => run(current, 'delete-source', async () => {
        await api(current, `${projectPath(current)}/sources/${encodeURIComponent(source.source_id)}`, { method: 'DELETE' })
        current.sources = current.sources.filter((item) => item.source_id !== source.source_id)
        await reloadAnalyticsCatalog(current)
        current.selectedSourceId = current.sources[0]?.source_id ?? ''
        current.preview = null
        current.profile = null
        current.project = await api(current, `/api/v1/consolidation/projects/${encodeURIComponent(current.projectId)}`)
        await reloadRelationships(current)
        if (current.selectedSourceId) await loadSource(current, current.selectedSourceId)
        await loadInitialProjectProfile(current)
      }), { disabled: Boolean(current.busy) }),
    )
    row.append(details, actions)
    panel.append(row)
  }
  if (current.preview) {
    const selected = current.sources.find((source) => source.source_id === current.selectedSourceId)
    const previewPanel = element('section', 'consolidation-preview')
    previewPanel.append(
      element('h3', '', `Vista previa · ${selected?.logical_name ?? 'Fuente'}`),
      element('p', '', `Mostrando hasta ${current.preview.records.length} de ${current.preview.rows.toLocaleString('es-DO')} filas.`),
      dataTable(current.preview.columns, current.preview.records, { wrapperClassName: 'native-table-wrap consolidation-preview-table' }),
    )
    panel.append(previewPanel)
  }
  return panel
}

function renderSources(current) {
  const section = element('section', 'consolidation-panel')
  section.append(element('h2', '', 'Fuentes de Datos'))
  if (!current.project) {
    section.append(feedback('info', 'Crea o selecciona un proyecto para administrar sus fuentes.'))
    return section
  }
  section.append(uploadCard(current), linealSourcesPanel(current), sourceList(current), renderInitialProjectProfile(current))
  return section
}

function renderProfile(current) {
  const section = element('section', 'consolidation-panel')
  section.append(element('h2', '', 'Perfilado de Datos'))
  if (!current.project) {
    section.append(feedback('info', 'Crea o selecciona un proyecto para perfilar sus fuentes.'))
    return section
  }
  if (!current.sources.length) {
    section.append(feedback('info', 'Agrega al menos una fuente para comenzar el perfilado.'))
    return section
  }
  const sourceSelect = selectInput('profile-source', current.sources.map((source) => ({
    value: source.source_id,
    label: `${source.logical_name} · ${source.rows.toLocaleString('es-DO')} filas`,
  })), current.selectedSourceId)
  sourceSelect.addEventListener('change', () => {
    current.selectedSourceId = sourceSelect.value
    current.profile = null
    current.preview = null
    void loadSource(current, sourceSelect.value)
  })
  section.append(field('Fuente', sourceSelect, 'native-field consolidation-profile-source'))
  if (!current.profile) {
    section.append(feedback('info', current.loadingSourceId ? 'Calculando el perfil de la fuente…' : 'Selecciona una fuente para calcular su perfil real en el servidor.'))
    return section
  }
  const profile = current.profile
  const stats = element('div', 'consolidation-profile-stats')
  stats.append(
    summaryMetric('Registros', profile.row_count.toLocaleString('es-DO')),
    summaryMetric('Columnas', String(profile.column_count)),
    summaryMetric('Nulos totales', profile.columns.reduce((total, column) => total + column.null_count, 0).toLocaleString('es-DO')),
  )
  section.append(stats)
  const records = profile.columns.map((column) => ({
    Columna: column.name,
    Normalizada: column.normalized_name,
    Tipo: column.data_type,
    Sugerencia: column.suggested_type,
    Significado: column.semantic_type,
    Nulos: `${column.null_count} (${column.null_percentage}%)`,
    Únicos: column.unique_values,
    Cardinalidad: column.cardinality,
    'Clave candidata': column.primary_key_candidate ? 'Posible PK' : column.foreign_key_candidate ? 'Posible FK' : '—',
    'Media / mínimo / máximo': [column.mean, column.minimum, column.maximum].filter((value) => value !== null).join(' / ') || '—',
  }))
  section.append(dataTable(
    ['Columna', 'Normalizada', 'Tipo', 'Sugerencia', 'Significado', 'Nulos', 'Únicos', 'Cardinalidad', 'Clave candidata', 'Media / mínimo / máximo'],
    records,
    { wrapperClassName: 'native-table-wrap consolidation-profile-table' },
  ))
  const detail = element('div', 'consolidation-profile-details')
  for (const column of profile.columns) {
    const card = element('article', 'consolidation-profile-column')
    card.append(element('strong', '', column.name))
    card.append(element('small', '', `Frecuentes: ${column.frequent_values.map((item) => `${item.value} (${item.count})`).join(', ') || 'sin valores'}`))
    if (column.common_patterns.length) card.append(element('small', '', `Patrones: ${column.common_patterns.join(' · ')}`))
    if (column.outlier_count !== null) card.append(element('small', '', `Posibles atípicos: ${column.outlier_count}`))
    detail.append(card)
  }
  section.append(detail)
  if (current.preview) {
    section.append(element('h3', 'consolidation-preview-title', 'Muestra de registros'))
    section.append(dataTable(current.preview.columns, current.preview.records, { wrapperClassName: 'native-table-wrap consolidation-preview-table' }))
  }
  section.append(feedback('info', 'Las sugerencias semánticas y estadísticas son indicios. El perfilado no convierte tipos ni modifica la fuente.'))
  return section
}

async function reloadRelationships(current) {
  const result = await api(current, projectPath(current, '/relationships'))
  current.relationships = result.relationships ?? []
  await refreshModelConfiguration(current, { preserveDraft: true })
}

function detectRelationships(current) {
  current.tab = 'relationships'
  run(current, 'detect-relationships', async () => {
    const result = await api(current, projectPath(current, '/relationships/detect'), { method: 'POST' })
    current.relationships = result.relationships ?? []
    await refreshModelConfiguration(current, { preserveDraft: true })
    current.notice = `Análisis terminado: ${current.relationships.length} relaciones propuestas o registradas.`
  })
}

function relationshipForm(current) {
  const form = element('form', 'data-native-card consolidation-create-form consolidation-relationship-form')
  form.append(element('h3', '', 'Crear relación manual'))
  const sourceOptions = current.sources.map((source) => ({ value: source.source_id, label: source.logical_name }))
  const sourceSelect = selectInput('relationship-source', sourceOptions, sourceOptions[0]?.value ?? '')
  const targetSelect = selectInput('relationship-target', sourceOptions, sourceOptions[1]?.value ?? '')
  const pairContainer = element('div', 'consolidation-key-pairs')
  const pairs = []
  let nextPairId = 0
  const columnsFor = (sourceId) => current.sources.find((source) => source.source_id === sourceId)?.columns ?? []
  const addPair = () => {
    const row = element('div', 'consolidation-key-pair')
    const pairId = nextPairId++
    const sourceColumn = selectInput(`relationship-source-column-${pairId}`, columnsFor(sourceSelect.value).map((value) => ({ value, label: value })), columnsFor(sourceSelect.value)[0] ?? '')
    const targetColumn = selectInput(`relationship-target-column-${pairId}`, columnsFor(targetSelect.value).map((value) => ({ value, label: value })), columnsFor(targetSelect.value)[0] ?? '')
    const pairHeading = element('div', 'consolidation-pair-heading')
    const pairLabel = element('strong')
    const pair = { row, sourceColumn, targetColumn, pairLabel }
    pairs.push(pair)
    pairLabel.textContent = `Par ${pairs.length}`
    pairHeading.append(
      pairLabel,
      button('Quitar par', 'data-native-button data-native-button--danger', () => {
        const index = pairs.indexOf(pair)
        if (index < 0 || pairs.length === 1) return
        pairs.splice(index, 1)
        row.remove()
        pairs.forEach((item, i) => { item.pairLabel.textContent = `Par ${i + 1}` })
      }),
    )
    row.append(
      pairHeading,
      field('Columna de origen', sourceColumn),
      field('Columna equivalente de destino', targetColumn),
    )
    pairContainer.append(row)
  }
  const refreshPairs = () => {
    const count = Math.max(1, pairs.length)
    pairs.length = 0
    pairContainer.replaceChildren()
    for (let index = 0; index < count; index += 1) addPair()
  }
  const cardinality = selectInput('relationship-cardinality', [
    { value: 'N:1', label: 'Muchos a uno (N:1)' },
    { value: '1:N', label: 'Uno a muchos (1:N)' },
    { value: '1:1', label: 'Uno a uno (1:1)' },
    { value: 'N:N', label: 'Muchos a muchos (N:N) · revisar' },
  ], 'N:1')
  const direction = selectInput('relationship-direction', [
    { value: 'single', label: 'Unidireccional' },
    { value: 'both', label: 'Bidireccional' },
    { value: 'none', label: 'Sin filtrado' },
  ], 'single')
  addPair()
  sourceSelect.addEventListener('change', refreshPairs)
  targetSelect.addEventListener('change', refreshPairs)
  const keys = element('section', 'consolidation-keys')
  const keyHeading = element('div', 'consolidation-section-heading')
  const keyTitle = element('div')
  keyTitle.append(
    element('h4', '', 'Pares de columnas de clave'),
    element('p', '', 'El orden de los pares define la clave compuesta.'),
  )
  keyHeading.append(keyTitle, button('Añadir par de columnas', 'data-native-button data-native-button--outline', addPair))
  keys.append(keyHeading, pairContainer)
  form.append(
    field('Tabla de origen', sourceSelect),
    field('Tabla de destino', targetSelect),
    keys,
    field('Cardinalidad observada', cardinality),
    field('Dirección de filtro', direction),
  )
  const create = button('Validar y proponer', 'data-native-button', null, {
    type: 'submit',
    disabled: current.sources.length < 2 || Boolean(current.busy),
  })
  const actions = element('div', 'consolidation-actions')
  actions.append(create)
  form.append(actions)
  form.addEventListener('submit', (event) => {
    event.preventDefault()
    const sourceColumns = pairs.map((pair) => pair.sourceColumn.value)
    const targetColumns = pairs.map((pair) => pair.targetColumn.value)
    if (!sourceColumns.length || !targetColumns.length) return
    run(current, 'manual-relationship', async () => {
      await api(current, projectPath(current, '/relationships'), {
        method: 'POST',
        body: {
          source_id: sourceSelect.value,
          source_columns: sourceColumns,
          target_id: targetSelect.value,
          target_columns: targetColumns,
          cardinality: cardinality.value,
          filter_direction: direction.value,
        },
      })
      await reloadRelationships(current)
      current.notice = 'Relación manual propuesta. Revisa las advertencias y confirma solo si su granularidad es correcta.'
    })
  })
  return form
}

function relationshipCard(current, relationship) {
  const card = element('article', 'data-native-card consolidation-relationship-card')
  const heading = element('div', 'consolidation-section-heading')
  const label = element('h3', '', `${relationship.source_table}.${relationship.source_columns.join(' + ')} → ${relationship.target_table}.${relationship.target_columns.join(' + ')}`)
  const statusLabels = { proposed: 'Pendiente', confirmed: 'Confirmada', rejected: 'Rechazada', inactive: 'Inactiva' }
  heading.append(label, element('span', `consolidation-status consolidation-status--${relationship.status}`, statusLabels[relationship.status] ?? relationship.status))
  card.append(heading)
  const evidence = element('div', 'consolidation-relationship-evidence')
  evidence.append(
    summaryMetric('Cardinalidad', relationship.cardinality, `Filtro ${relationship.filter_direction}`),
    summaryMetric('Confianza', relationship.confidence === null ? 'Manual' : `${relationship.confidence}/100`, relationship.confidence_band),
    summaryMetric('Valores únicos cubiertos', `${(relationship.unique_value_coverage * 100).toFixed(1)}%`, `${relationship.matched_unique_values} coincidencias`),
    summaryMetric('Filas cubiertas', `${(relationship.row_coverage * 100).toFixed(1)}%`, `${relationship.matched_records} coincidentes · ${relationship.unmatched_records} sin correspondencia`),
    summaryMetric('Duplicados destino', String(relationship.target_duplicates), `Nulos origen/destino: ${relationship.source_nulls}/${relationship.target_nulls}`),
  )
  card.append(evidence, element('p', 'consolidation-note', relationship.explanation))
  if (relationship.candidate_discovery_sampled) {
    card.append(element('small', 'consolidation-relationship-explanation', 'La búsqueda inicial usó una muestra reproducible; la puntuación y la cobertura se calcularon sobre todas las filas.'))
  }
  const evidenceItems = Object.entries(relationship.evidence ?? {})
    .filter(([, value]) => Number.isFinite(value))
    .map(([name, value]) => `${name.replaceAll('_', ' ')} ${(value * 100).toFixed(0)}%`)
  card.append(element('small', 'consolidation-relationship-explanation', evidenceItems.length
    ? `Componentes de evidencia: ${evidenceItems.join(' · ')}`
    : 'Puntuación automática: no evaluada. La cobertura se calcula con las claves seleccionadas.'))
  if (relationship.risk_of_multiplication) {
    card.append(feedback('info', 'Riesgo de multiplicación detectado. No se ejecutan JOIN ni se agregan importes en esta etapa.'))
  }
  for (const warning of relationship.warnings ?? []) card.append(feedback('info', warning))
  if (relationship.sample_matches?.length) {
    card.append(element('small', 'consolidation-relationship-explanation', `Ejemplos coincidentes: ${relationship.sample_matches.map((item) => `${item.value} (${item.source_rows} origen / ${item.target_rows} destino)`).join(' · ')}`))
  }
  if (relationship.sample_unmatched?.length) {
    card.append(element('small', 'consolidation-relationship-explanation', `Ejemplos sin correspondencia: ${relationship.sample_unmatched.map((item) => `${item.value} (${item.source_rows} filas)`).join(' · ')}`))
  }
  const actions = element('div', 'consolidation-actions')
  actions.append(button('Validar todas las filas', 'data-native-button data-native-button--outline', () => run(current, `validate-${relationship.relationship_id}`, async () => {
    const validation = await api(current, projectPath(current, `/relationships/${encodeURIComponent(relationship.relationship_id)}/validate`), { method: 'POST' })
    await reloadRelationships(current)
    current.notice = validation.valid
      ? `Validación completa: cardinalidad ${validation.cardinality}, cobertura ${Math.round(validation.row_coverage * 100)}%.`
      : `La validación detectó riesgos: ${validation.warnings.join(' ') || 'revisa la cardinalidad o las claves.'}`
  }), { disabled: Boolean(current.busy) }))
  if (relationship.status === 'proposed') {
    actions.append(
      button('Confirmar', 'data-native-button', () => run(current, `confirm-${relationship.relationship_id}`, async () => {
        await api(current, projectPath(current, `/relationships/${encodeURIComponent(relationship.relationship_id)}/decision`), {
          method: 'POST', body: { decision: 'confirm' },
        })
        await reloadRelationships(current)
        current.notice = 'Relación confirmada después de validar sus claves y cardinalidad.'
      }), {
        disabled: Boolean(current.busy) || relationship.validation_state !== 'full' || relationship.cardinality === 'N:N' || (relationship.confidence !== null && relationship.confidence < 50),
      }),
      button('Rechazar', 'data-native-button data-native-button--outline', () => run(current, `reject-${relationship.relationship_id}`, async () => {
        await api(current, projectPath(current, `/relationships/${encodeURIComponent(relationship.relationship_id)}/decision`), {
          method: 'POST', body: { decision: 'reject' },
        })
        await reloadRelationships(current)
      }), { disabled: Boolean(current.busy) }),
    )
  }
  actions.append(button('Eliminar', 'data-native-button data-native-button--danger', () => run(current, `delete-${relationship.relationship_id}`, async () => {
    await api(current, projectPath(current, `/relationships/${encodeURIComponent(relationship.relationship_id)}`), { method: 'DELETE' })
    await reloadRelationships(current)
  }), { disabled: Boolean(current.busy) }))
  card.append(actions)
  return card
}

function renderRelationships(current) {
  const section = element('section', 'consolidation-panel')
  const heading = element('div', 'consolidation-section-heading consolidation-relationships-heading')
  heading.append(element('h2', '', 'Relaciones Inteligentes'))
  section.append(heading)
  if (!current.project) {
    section.append(feedback('info', 'Crea o selecciona un proyecto para detectar relaciones entre sus fuentes.'))
    return section
  }
  section.append(feedback('info', 'Las recomendaciones son evidencia relativa, no probabilidades. Ninguna relación se activa automáticamente; no se ejecutan combinaciones ni se alteran datos.'))
  heading.append(button(current.busy === 'detect-relationships' ? 'Analizando…' : 'Detectar relaciones', 'data-native-button', () => detectRelationships(current), { disabled: Boolean(current.busy) || current.sources.length < 2 }))
  section.append(relationshipForm(current))
  if (!current.relationships.length) {
    section.append(feedback('info', current.sources.length < 2
      ? 'Agrega al menos dos fuentes para comparar posibles relaciones.'
      : 'Todavía no hay relaciones. Detecta sugerencias o crea una manualmente.'))
    return section
  }
  const list = element('div', 'consolidation-relationship-list')
  for (const relationship of current.relationships) list.append(relationshipCard(current, relationship))
  section.append(list)
  return section
}

function renderModeler(current) {
  if (!current.project) {
    const section = element('section', 'consolidation-panel')
    section.append(element('h2', '', 'Modelador de Datos'), feedback('info', 'Crea o selecciona un proyecto con fuentes para construir su modelo visual.'))
    return section
  }
  const workspace = element('section', 'consolidation-modeler-workspace')
  if (current.modelAutoBuildError) {
    workspace.append(feedback('warning', `No se pudo crear el mapa automático: ${current.modelAutoBuildError}`))
  } else if (current.modelDraft?.auto_generated) {
    workspace.append(feedback('info',
      'Mapa inicial generado automáticamente. Incluye las fuentes del proyecto y las relaciones confirmadas; las propuestas no se confirman ni se usan para cálculos. Las consultas vuelven a validar las claves antes de unir datos.'))
  }
  workspace.append(renderDataModeler({
    sources: current.sources,
    relationships: current.relationships,
    model: current.modelDraft,
    canvasView: current.modelCanvasView,
    diagnostics: current.modelDiagnostics,
    profiles: current.modelProfiles,
    selectedTableId: current.selectedModelTableId,
    selectedRelationshipId: current.selectedModelRelationshipId,
    saved: !current.modelDirty,
    busy: Boolean(current.busy),
    storageMode: current.project.storage_mode,
    onChange: (draft) => {
      current.modelDraft = draft
      current.modelDirty = true
    },
    onSave: () => run(current, 'save-model', async () => {
      await saveModelDraft(current)
      current.notice = current.project.storage_mode === 'persistent'
        ? `Modelo guardado en la revisión ${current.modelRevision}; no se reescribieron snapshots ni datos tabulares.`
        : 'Modelo guardado en el borrador temporal. Guarda el proyecto para conservarlo tras reiniciar o cerrar la sesión.'
    }),
    onValidate: () => run(current, 'validate-model', async () => {
      current.modelDiagnostics = await api(current, projectPath(current, '/model/validate'), { method: 'POST' })
      current.notice = `Validación terminada: ${current.modelDiagnostics.counts.error} errores y ${current.modelDiagnostics.counts.warning} advertencias.`
    }),
    onCreateRelationship: (definition) => run(current, 'create-model-relationship', async () => {
      const created = await api(current, projectPath(current, '/relationships'), { method: 'POST', body: definition })
      await reloadRelationships(current)
      current.selectedModelRelationshipId = created.relationship_id
      await refreshModelConfiguration(current, { preserveDraft: true })
      current.notice = 'Relación validada y propuesta; confirma su estado desde Relaciones Inteligentes.'
    }),
    onEditRelationship: (relationshipId, definition) => run(current, `edit-model-relationship-${relationshipId}`, async () => {
      await api(current, projectPath(current, `/relationships/${encodeURIComponent(relationshipId)}`), {
        method: 'PATCH', body: definition,
      })
      await reloadRelationships(current)
      await refreshModelConfiguration(current, { preserveDraft: true })
      current.notice = 'Dirección declarada actualizada. No implica propagación analítica efectiva.'
    }),
    onDeleteRelationship: (relationshipId) => run(current, `delete-model-relationship-${relationshipId}`, async () => {
      await api(current, projectPath(current, `/relationships/${encodeURIComponent(relationshipId)}`), { method: 'DELETE' })
      current.selectedModelRelationshipId = ''
      await reloadRelationships(current)
      await refreshModelConfiguration(current, { preserveDraft: true })
      current.notice = 'Relación eliminada del modelo del proyecto.'
    }),
    onProfile: (sourceId) => run(current, `profile-model-source-${sourceId}`, async () => {
      current.selectedModelTableId = sourceId
      const profile = await api(current, projectPath(current, `/sources/${encodeURIComponent(sourceId)}/profile`))
      current.modelProfiles = { ...current.modelProfiles, [sourceId]: profile }
    }),
    onSelectTable: (sourceId) => {
      current.selectedModelTableId = sourceId
      current.selectedModelRelationshipId = ''
      if (sourceId && !current.modelProfiles[sourceId] && !current.busy) {
        run(current, `profile-model-source-${sourceId}`, async () => {
          const profile = await api(current, projectPath(current, `/sources/${encodeURIComponent(sourceId)}/profile`))
          current.modelProfiles = { ...current.modelProfiles, [sourceId]: profile }
        })
      }
    },
  }))
  return workspace
}

function renderTransformations(current) {
  if (!current.project) {
    const section = element('section', 'consolidation-panel')
    section.append(element('h2', '', 'Transformación de Datos'), feedback('info', 'Crea o selecciona un proyecto con fuentes para definir pipelines reproducibles.'))
    return section
  }
  return renderDataTransformations({
    sources: current.sources,
    pipelines: current.pipelines,
    selectedPipelineId: current.selectedPipelineId,
    pipelineDraft: current.pipelineDraft,
    editingStepId: current.editingStepId,
    preview: current.pipelinePreview,
    execution: current.pipelineExecution,
    busy: Boolean(current.busy),
    onSelectPipeline: (pipelineId) => {
      current.selectedPipelineId = pipelineId
      current.pipelineDraft = JSON.parse(JSON.stringify(current.pipelines.find((item) => item.pipeline_id === pipelineId) ?? null))
      current.pipelineExecution = current.pipelineDraft?.last_execution ?? null
      current.editingStepId = ''
      current.pipelinePreview = null
      render(current.container)
    },
    onEditStep: (stepId) => {
      current.editingStepId = stepId ?? ''
      render(current.container)
    },
    onDraftChange: (draft) => {
      current.pipelineDraft = draft
      render(current.container)
    },
    onCreate: (name, sourceId) => run(current, 'create-pipeline', async () => {
      const saved = await api(current, projectPath(current, '/pipelines'), {
        method: 'POST',
        body: { expected_revision: current.processingRevision, name, source_ids: [sourceId], depends_on: [], operations: [] },
      })
      syncConfigurationRevision(current, saved.revision)
      current.pipelines = [...current.pipelines, saved.pipeline]
      current.selectedPipelineId = saved.pipeline.pipeline_id
      current.pipelineDraft = JSON.parse(JSON.stringify(saved.pipeline))
      current.editingStepId = ''
      current.notice = 'Pipeline declarativo guardado en la metadata del proyecto.'
    }),
    onSave: () => run(current, 'save-pipeline', async () => {
      const saved = await savePipelineDraft(current)
      current.notice = `Pipeline guardado en la revisión ${saved.revision}. Los resultados anteriores, si existen, quedan marcados desactualizados.`
    }),
    onPreview: (offset = 0) => run(current, 'preview-pipeline', async () => {
      await savePipelineDraft(current)
      current.pipelinePreview = await api(current, projectPath(current, `/pipelines/${encodeURIComponent(current.selectedPipelineId)}/preview`), {
        method: 'POST', body: { offset, limit: 50 },
      })
      current.notice = `Vista previa calculada: ${current.pipelinePreview.rows} filas × ${current.pipelinePreview.columns.length} columnas; no se materializó.`
    }),
    onExecute: () => run(current, 'execute-pipeline', async () => {
      await saveModelDraft(current).catch((error) => { if (!current.modelDirty) return; throw error })
      current.modelRevision = current.processingRevision
      await savePipelineDraft(current)
      current.pipelineExecution = await api(current, projectPath(current, `/pipelines/${encodeURIComponent(current.selectedPipelineId)}/execute`), { method: 'POST' })
      render(current.container)
      await monitorPipelineExecution(current, current.pipelineExecution.execution_id)
    }),
    onCancelExecution: () => {
      const execution = current.pipelineExecution
      if (!execution?.execution_id) return
      void api(current, projectPath(current, `/executions/${encodeURIComponent(execution.execution_id)}/cancel`), { method: 'POST' })
        .then((updated) => {
          if (state !== current) return
          current.pipelineExecution = { ...current.pipelineExecution, ...updated }
          render(current.container)
        })
        .catch((error) => {
          if (state === current) { current.error = error.message; render(current.container) }
        })
    },
    onDelete: () => run(current, 'delete-pipeline', async () => {
      const pipelineId = current.selectedPipelineId
      const result = await api(current, projectPath(current, `/pipelines/${encodeURIComponent(pipelineId)}?expected_revision=${current.processingRevision}`), { method: 'DELETE' })
      syncConfigurationRevision(current, result.revision)
      current.pipelines = current.pipelines.filter((item) => item.pipeline_id !== pipelineId)
      current.selectedPipelineId = current.pipelines[0]?.pipeline_id ?? ''
      current.pipelineDraft = current.pipelines[0] ? JSON.parse(JSON.stringify(current.pipelines[0])) : null
      current.sources = (await api(current, projectPath(current, '/sources'))).sources
      await reloadAnalyticsCatalog(current)
      await loadInitialProjectProfile(current)
      current.notice = 'Pipeline eliminado; cualquier resultado materializado se conserva como fuente derivada independiente.'
    }),
  })
}

function pipelineRequestBody(draft, expectedRevision) {
  return {
    expected_revision: expectedRevision,
    name: draft.name,
    source_ids: draft.source_ids ?? [],
    depends_on: draft.depends_on ?? [],
    operations: (draft.operations ?? []).map(({ step_id, name, type, parameters, enabled }) => ({ step_id, name, type, parameters, enabled })),
  }
}

function renderQuality(current) {
  if (!current.project) {
    const section = element('section', 'consolidation-panel')
    section.append(element('h2', '', 'Calidad de Datos'), feedback('info', 'Crea o selecciona un proyecto para definir reglas sobre una fuente.'))
    return section
  }
  return renderDataQuality({
    sources: current.sources,
    rules: current.qualityRules,
    sourceId: current.qualitySourceId,
    report: current.qualityReport,
    busy: Boolean(current.busy),
    onSourceChange: (sourceId) => { current.qualitySourceId = sourceId; current.qualityReport = null; current.qualityOffset = 0; render(current.container) },
    onSaveRules: (rules) => run(current, 'save-quality-rules', async () => {
      const result = await api(current, projectPath(current, '/quality/rules'), {
        method: 'PUT', body: { expected_revision: current.processingRevision, rules },
      })
      current.qualityRules = result.quality_rules
      syncConfigurationRevision(current, result.revision)
      current.notice = `Reglas de calidad guardadas en la revisión ${result.revision}.`
    }),
    onRun: (offset = 0) => run(current, 'run-quality', async () => {
      current.qualityOffset = offset
      current.qualityReport = await api(current, projectPath(current, '/quality/run'), {
        method: 'POST', body: { source_id: current.qualitySourceId, offset, limit: 50 },
      })
      current.notice = `Análisis completo: ${current.qualityReport.rows} filas y ${current.qualityReport.rules_failed} reglas con incumplimientos.`
    }),
  })
}

function renderAnalytics(current) {
  if (!current.project) {
    const section = element('section', 'consolidation-panel')
    section.append(element('h2', '', 'Análisis de Datos'), feedback('info', 'Crea o selecciona un proyecto con fuentes para configurar el catálogo semántico.'))
    return section
  }
  return renderAnalyticalWorkspace({
    sources: current.sources,
    catalog: current.analyticsCatalog,
    subtab: current.analyticsSubtab,
    query: current.analyticsQuery,
    result: current.analyticsResult,
    diagnostics: current.analyticsDiagnostics,
    busy: Boolean(current.busy),
    onSubtab: (subtab) => {
      current.analyticsSubtab = subtab
      if (subtab === 'indicators' && !current.analyticsIndicators) {
        run(current, 'load-analytics-indicators', async () => reloadAnalyticsIndicators(current))
      } else render(current.container)
    },
    onQueryChange: (query) => {
      current.analyticsQuery = query
      current.analyticsResult = null
      current.analyticsDiagnostics = null
      current.analyticsDrillthrough = null
      current.analyticsDrillthroughRequest = null
      render(current.container)
    },
    onExport: () => exportQuery(current),
    onRunQuery: (timeContext) => {
      current.analyticsSubtab = 'explorer'
      run(current, 'analytics-query', async () => {
        await executeAnalyticsQuery(current, timeContext ?? null)
      })
    },
    onSaveQuery: (name, query) => run(current, 'save-analytics-query', async () => {
      current.analyticsQuery = query
      await saveAnalyticsQuery(current, name, query)
    }),
    onSaveCatalog: (catalog) => run(current, 'save-analytics-catalog', async () => {
      await saveAnalyticsCatalog(current, catalog)
    }),
    onVersionMeasure: (measure) => run(current, 'version-arex-measure', async () => {
      await versionSemanticMeasure(current, measure)
    }),
    onArchiveMeasure: (measure) => run(current, 'archive-arex-measure', async () => {
      await archiveSemanticMeasure(current, measure)
    }),
    indicatorLibrary: current.analyticsIndicators,
    selectedIndicatorId: current.selectedAnalyticsIndicatorId,
    indicatorMappings: current.analyticsIndicatorMappings[current.selectedAnalyticsIndicatorId] ?? {},
    indicatorPreview: current.analyticsIndicatorPreview,
    indicatorSearch: current.analyticsIndicatorSearch,
    indicatorCategory: current.analyticsIndicatorCategory,
    onSelectIndicator: (templateId) => {
      current.selectedAnalyticsIndicatorId = templateId
      current.analyticsIndicatorPreview = null
      current.analyticsIndicatorMappings[templateId] ??= {}
      render(current.container)
    },
    onIndicatorSearch: (value) => { current.analyticsIndicatorSearch = value },
    onIndicatorCategory: (value) => { current.analyticsIndicatorCategory = value },
    onIndicatorMappingChange: (templateId, fieldId, value) => {
      current.analyticsIndicatorMappings[templateId] = { ...current.analyticsIndicatorMappings[templateId], [fieldId]: value }
      current.analyticsIndicatorPreview = null
      render(current.container)
    },
    onPreviewIndicator: (config) => run(current, 'preview-analytics-indicator', async () => {
      await previewAnalyticsIndicator(current, config)
    }),
    onConfigureIndicator: (config) => run(current, 'save-analytics-indicator', async () => {
      await saveAnalyticsIndicator(current, config)
    }),
    drillthrough: current.analyticsDrillthrough,
    drillthroughRequest: current.analyticsDrillthroughRequest,
    onDrillThrough: (measureId, dimensionKeys = {}) => run(current, 'analytics-drill-through', async () => {
      await executeAnalyticsDrillthrough(current, {
        measure_id: measureId,
        dimension_keys: Object.fromEntries(Object.entries(dimensionKeys).filter(([key, value]) => value !== undefined)),
        offset: 0,
      })
    }),
    onDrillPage: (offset) => run(current, 'analytics-drill-through-page', async () => {
      await executeAnalyticsDrillthrough(current, { ...current.analyticsDrillthroughRequest, offset })
    }),
    onCloseDrillthrough: () => { current.analyticsDrillthrough = null; current.analyticsDrillthroughRequest = null; render(current.container) },
    onDrillSearch: (search) => run(current, 'analytics-drill-through-search', async () => {
      await executeAnalyticsDrillthrough(current, { ...current.analyticsDrillthroughRequest, search, offset: 0 })
    }),
    onDrillColumns: (sourceId, selectedColumns) => run(current, 'analytics-drill-through-columns', async () => {
      const request = current.analyticsDrillthroughRequest
      await executeAnalyticsDrillthrough(current, {
        ...request,
        columns_by_source: { ...(request.columns_by_source ?? {}), [sourceId]: selectedColumns },
        columns: [], offset: 0,
      })
    }),
    onDrillSort: (sourceId, fieldName, direction) => run(current, 'analytics-drill-through-sort', async () => {
      const request = current.analyticsDrillthroughRequest
      await executeAnalyticsDrillthrough(current, {
        ...request,
        sort_by_by_source: { ...(request.sort_by_by_source ?? {}), [sourceId]: fieldName ? [{ field: fieldName, direction }] : [] },
        sort_by: [], offset: 0,
      })
    }),
    onRunSaved: (query) => run(current, 'run-saved-analytics-query', async () => {
      await executeAnalyticsQuery(current, null, query)
    }),
    onDeleteSaved: (queryId) => run(current, 'delete-analytics-query', async () => {
      await deleteAnalyticsQuery(current, queryId)
    }),
  })
}

function renderMasterData(current) {
  if (!current.project) {
    const section = element('section', 'consolidation-panel')
    section.append(element('h2', '', 'Datos Maestros'), feedback('info', 'Selecciona un proyecto de Consolidación para administrar dominios empresariales.'))
    return section
  }
  return renderMdmWorkspace({
    project: current.project,
    sources: current.sources,
    domains: current.mdmDomains,
    domain: current.mdmDomain,
    draft: current.mdmDraft,
    subtab: current.mdmSubtab,
    run: current.mdmRun,
    runs: current.mdmRuns,
    runTotal: current.mdmRunTotal,
    runOffset: current.mdmRunOffset,
    candidates: current.mdmCandidates,
    candidateTotal: current.mdmCandidateTotal,
    candidateOffset: current.mdmCandidateOffset,
    candidateFilters: current.mdmCandidateFilterDraft,
    goldenRecords: current.mdmGoldenRecords,
    goldenOffset: current.mdmGoldenOffset,
    selectedMasterId: current.mdmSelectedMasterId,
    members: current.mdmMembers,
    memberOffset: current.mdmMemberOffset,
    relations: current.mdmRelations,
    relationOffset: current.mdmRelationOffset,
    dictionary: current.mdmDictionary,
    dictionaryOffset: current.mdmDictionaryOffset,
    audit: current.mdmAudit,
    auditOffset: current.mdmAuditOffset,
    preview: current.mdmPreview,
    previewOffset: current.mdmPreviewOffset,
    publication: current.mdmPublication,
    busy: Boolean(current.busy),
    callbacks: {
      onSubtab: (subtab) => { current.mdmSubtab = subtab; render(current.container) },
      onDraftChange: (draft, refresh = false) => {
        current.mdmDraft = draft
        if (refresh) render(current.container)
      },
      onNewDomain: () => {
        current.mdmDomain = null
        current.mdmDraft = createMdmDraft(current.sources)
        render(current.container)
      },
      onSelectDomain: (domainId) => run(current, 'load-mdm-domain', async () => {
        await loadMdmData(current, domainId)
      }),
      onRunHistoryPage: (offset) => run(current, 'page-mdm-runs', async () => {
        await loadMdmCollectionPage(current, 'runs', offset)
      }),
      onSelectRun: (runId) => run(current, 'select-mdm-run', async () => {
        const domainId = current.mdmDomain.domain_id
        const selected = await api(current, projectPath(current, `/mdm/domains/${encodeURIComponent(domainId)}/runs/${encodeURIComponent(runId)}`))
        current.mdmRun = selected
        current.mdmCandidates = []
        current.mdmCandidateTotal = 0
        current.mdmCandidateOffset = 0
        if (selected.status === 'completed') await reloadMdmCandidates(current, 0)
        else if (['pending', 'running', 'cancellation_requested'].includes(selected.status)) scheduleMdmPoll(current, domainId, runId)
      }),
      onSaveDomain: () => run(current, 'save-mdm-domain', async () => {
        const draft = current.mdmDraft
        const body = {
          ...draft,
          expected_revision: current.mdmDomain?.revision ?? 0,
          ...(current.mdmDomain ? { domain_id: current.mdmDomain.domain_id } : {}),
          source_mappings: draft.source_mappings.map((mapping) => ({
            ...mapping,
            record_key_columns: mapping.record_key_columns.filter(Boolean).slice(0, 5),
            attributes: Object.fromEntries(Object.entries(mapping.attributes).filter(([, column]) => Boolean(column))),
          })),
        }
        const response = await api(current, projectPath(current, current.mdmDomain
          ? `/mdm/domains/${encodeURIComponent(current.mdmDomain.domain_id)}` : '/mdm/domains'), {
          method: current.mdmDomain ? 'PUT' : 'POST', body,
        })
        await reloadMdmDomains(current, response.domain_id)
        current.notice = `Dominio «${response.name}» guardado en la revisión ${response.revision}.`
      }),
      onRun: () => run(current, 'run-mdm', async () => {
        const response = await api(current, projectPath(current, `/mdm/domains/${encodeURIComponent(current.mdmDomain.domain_id)}/runs`), {
          method: 'POST', body: { expected_revision: current.mdmDomain.revision },
        })
        current.mdmRun = response
        current.notice = `Ejecución ${response.run_id} en cola; puedes continuar usando AREX mientras se procesa.`
        scheduleMdmPoll(current, current.mdmDomain.domain_id, response.run_id, 350)
      }),
      onCancel: () => run(current, 'cancel-mdm-run', async () => {
        const domainId = current.mdmDomain.domain_id
        const runId = current.mdmRun.run_id
        const response = await api(current, projectPath(current, `/mdm/domains/${encodeURIComponent(domainId)}/runs/${encodeURIComponent(runId)}/cancel`), {
          method: 'POST', body: { reason: 'Cancelación solicitada desde Datos Maestros.' },
        })
        current.mdmRun = response
        current.notice = 'Cancelación cooperativa solicitada; se confirmará entre etapas o lotes de procesamiento.'
        scheduleMdmPoll(current, domainId, runId, 350)
      }),
      onSourceChange: (sourceId) => { current.mdmPreviewSourceId = sourceId; current.mdmPreview = null; current.mdmPreviewOffset = 0; render(current.container) },
      onAttributeChange: (attributeId) => { current.mdmPreviewAttributeId = attributeId; current.mdmPreview = null; current.mdmPreviewOffset = 0; render(current.container) },
      sourceId: current.mdmPreviewSourceId,
      attributeId: current.mdmPreviewAttributeId,
      onPreview: () => run(current, 'preview-mdm-normalization', async () => {
        await loadMdmPreview(current, 0)
      }),
      onPreviewPage: (offset) => run(current, 'page-mdm-normalization-preview', async () => loadMdmPreview(current, offset)),
      onDecision: (candidateId, decision) => run(current, 'decide-mdm-candidate', async () => {
        await api(current, projectPath(current, `/mdm/domains/${encodeURIComponent(current.mdmDomain.domain_id)}/runs/${encodeURIComponent(current.mdmRun.run_id)}/candidates/${encodeURIComponent(candidateId)}/decision`), {
          method: 'POST', body: { expected_revision: current.mdmDomain.revision, decision, reason: '', conditions: {} },
        })
        current.notice = decision === 'duplicate'
          ? 'Identidad confirmada manualmente; se recalculó el Golden Record y quedó registrada la auditoría.'
          : `Decisión «${decision}» registrada; no se fusionaron automáticamente los registros.`
        await loadMdmData(current, current.mdmDomain.domain_id)
      }),
      onPage: (offset) => run(current, 'page-mdm-candidates', async () => reloadMdmCandidates(current, offset)),
      onCandidateFilterDraft: (filters) => {
        current.mdmCandidateFilterDraft = { ...filters }
        render(current.container)
      },
      onCandidateFiltersChange: (filters) => run(current, 'filter-mdm-candidates', async () => {
        current.mdmCandidateFilterDraft = { ...filters }
        current.mdmCandidateFilters = Object.fromEntries(Object.entries(filters).map(([key, value]) => [
          key, key === 'min_score' || key === 'max_score' ? (value === '' ? '' : Number(value)) : value,
        ]))
        await reloadMdmCandidates(current, 0)
      }),
      onGoldenPage: (offset) => run(current, 'page-mdm-golden-records', async () => loadMdmCollectionPage(current, 'golden', offset)),
      onMemberPage: (offset) => run(current, 'page-mdm-members', async () => loadMdmCollectionPage(current, 'members', offset)),
      onRelationPage: (offset) => run(current, 'page-mdm-relations', async () => loadMdmCollectionPage(current, 'relations', offset)),
      onDictionaryPage: (offset) => run(current, 'page-mdm-dictionary', async () => loadMdmCollectionPage(current, 'dictionary', offset)),
      onAuditPage: (offset) => run(current, 'page-mdm-audit', async () => loadMdmCollectionPage(current, 'audit', offset)),
      onSelectMaster: (masterId) => run(current, 'load-mdm-members', async () => {
        current.mdmSelectedMasterId = masterId
        current.mdmMemberOffset = 0
        await loadMdmCollectionPage(current, 'members', 0)
      }),
      onOverride: (override) => run(current, 'override-mdm-attribute', async () => {
        const attribute = current.mdmDomain.attributes.find((item) => item.attribute_id === override.attribute_id)
        let value = override.value
        if (attribute?.data_type === 'number' && value !== '') value = Number(value)
        if (attribute?.data_type === 'boolean') value = value === 'true'
        await api(current, projectPath(current, `/mdm/domains/${encodeURIComponent(current.mdmDomain.domain_id)}/golden-records/${encodeURIComponent(override.master_id)}/attributes`), {
          method: 'PATCH', body: { ...override, value },
        })
        await loadMdmDomains(current, current.mdmDomain.domain_id)
        current.notice = 'Corrección maestra guardada con procedencia y motivo.'
      }),
      onRemoveMember: (member) => run(current, 'remove-mdm-member', async () => {
        const suffix = `/mdm/domains/${encodeURIComponent(current.mdmDomain.domain_id)}/golden-records/${encodeURIComponent(member.master_id)}/members/${encodeURIComponent(member.source_id)}/${encodeURIComponent(member.record_key)}?expected_revision=${member.expected_revision}`
        await api(current, projectPath(current, suffix), { method: 'DELETE' })
        await loadMdmDomains(current, current.mdmDomain.domain_id)
        current.notice = 'Registro de origen separado del grupo; la decisión quedó auditada.'
      }),
      onSaveDictionary: (entry) => run(current, 'save-mdm-dictionary', async () => {
        const response = await api(current, projectPath(current, `/mdm/domains/${encodeURIComponent(current.mdmDomain.domain_id)}/dictionary`), {
          method: 'POST', body: { ...entry, expected_revision: 0 },
        })
        await loadMdmDomains(current, current.mdmDomain.domain_id)
        current.notice = `Equivalencia guardada en la revisión ${response.revision}; el diccionario permanece aislado por proyecto y empresa.`
      }),
      onDeactivateDictionary: (entryId) => run(current, 'deactivate-mdm-dictionary', async () => {
        await api(current, projectPath(current, `/mdm/domains/${encodeURIComponent(current.mdmDomain.domain_id)}/dictionary/${encodeURIComponent(entryId)}`), {
          method: 'DELETE', body: { expected_revision: current.mdmDomain.revision },
        })
        await loadMdmDomains(current, current.mdmDomain.domain_id)
        current.notice = 'Equivalencia desactivada sin borrar su registro histórico; el dominio y los runs se marcaron con nueva revisión.'
      }),
      onRemoveRelation: (relationId) => run(current, 'remove-mdm-relation', async () => {
        await api(current, projectPath(current, `/mdm/domains/${encodeURIComponent(current.mdmDomain.domain_id)}/relations/${encodeURIComponent(relationId)}`), {
          method: 'DELETE', body: { expected_revision: current.mdmDomain.revision },
        })
        await loadMdmDomains(current, current.mdmDomain.domain_id)
        current.notice = 'Relación revertida y decisión devuelta a revisión; la auditoría conserva el cambio.'
      }),
      onPublish: () => run(current, 'publish-mdm', async () => {
        const response = await api(current, projectPath(current, `/mdm/domains/${encodeURIComponent(current.mdmDomain.domain_id)}/publish`), {
          method: 'POST', body: { expected_revision: current.mdmDomain.revision },
        })
        current.sources = (await api(current, projectPath(current, '/sources'))).sources
        await loadInitialProjectProfile(current)
        await loadMdmDomains(current, current.mdmDomain.domain_id)
        current.notice = `Dataset maestro publicado como fuente derivada ${response.publication.source_id}; SHA-256 ${response.publication.semantic_sha256}.`
      }),
    },
  })
}

async function reloadSavedModels(current, offset = current.savedModelsOffset) {
  const query = new URLSearchParams({ offset: String(offset), limit: String(current.savedModelsLimit) })
  if (current.savedModelsSearch) query.set('search', current.savedModelsSearch)
  if (current.savedModelsStatus) query.set('status', current.savedModelsStatus)
  if (current.savedModelsCategory) query.set('category', current.savedModelsCategory)
  if (current.savedModelsAfter) query.set('published_after', new Date(`${current.savedModelsAfter}T00:00:00Z`).toISOString())
  if (current.savedModelsBefore) {
    const until = new Date(`${current.savedModelsBefore}T00:00:00Z`)
    until.setUTCDate(until.getUTCDate() + 1)
    query.set('published_before', until.toISOString())
  }
  const response = await api(current, `/api/v1/consolidation/models?${query}`)
  if (state !== current) return
  current.savedModels = response.items ?? []
  current.savedModelsTotal = response.total ?? 0
  current.savedModelsOffset = response.offset ?? offset
  if (current.savedModel) {
    current.savedModel = current.savedModels.find((item) => item.model_id === current.savedModel.model_id) ?? current.savedModel
    current.savedModel = { ...current.savedModel, versions: current.savedModelVersions }
  }
}

async function selectSavedModel(current, model) {
  const detail = await api(current, `/api/v1/consolidation/models/${encodeURIComponent(model.model_id)}`)
  if (state !== current) return
  current.savedModel = detail
  current.savedModelVersion = null
  current.savedModelVersions = await api(current, `/api/v1/consolidation/models/${encodeURIComponent(model.model_id)}/versions`)
  if (state !== current) return
  current.savedModel = { ...detail, versions: current.savedModelVersions }
  const targetVersion = detail.current_version ?? current.savedModelVersions[0]?.version
  if (targetVersion) {
    current.savedModelVersion = await api(
      current, `/api/v1/consolidation/models/${encodeURIComponent(model.model_id)}/versions/${targetVersion}`,
    )
  }
}

function renderSavedModels(current) {
  return renderModelRegistry({
    project: current.project,
    items: current.savedModels,
    total: current.savedModelsTotal,
    offset: current.savedModelsOffset,
    limit: current.savedModelsLimit,
    search: current.savedModelsSearch,
    status: current.savedModelsStatus,
    category: current.savedModelsCategory,
    after: current.savedModelsAfter,
    before: current.savedModelsBefore,
    selected: current.savedModel ? { ...current.savedModel, versions: current.savedModelVersions } : null,
    version: current.savedModelVersion,
    versions: current.savedModelVersions,
    busy: Boolean(current.busy),
    onSearch: (search, status) => run(current, 'search-saved-models', async () => {
      current.savedModelsSearch = search
      current.savedModelsStatus = status.status
      current.savedModelsCategory = status.category
      current.savedModelsAfter = status.after
      current.savedModelsBefore = status.before
      current.savedModel = null
      current.savedModelVersion = null
      current.savedModelVersions = []
      await reloadSavedModels(current, 0)
    }),
    onPage: (offset) => run(current, 'page-saved-models', async () => {
      await reloadSavedModels(current, Number.isInteger(offset) ? offset : current.savedModelsOffset)
    }),
    onSelect: (model) => run(current, 'select-saved-model', async () => selectSavedModel(current, model)),
    onCreate: (details) => run(current, 'create-model-draft', async () => {
      if (!current.projectId) throw new Error('Selecciona el proyecto de origen que quieres publicar.')
      const project = await api(current, `/api/v1/consolidation/projects/${encodeURIComponent(current.projectId)}`)
      current.project = project
      if (project.storage_mode !== 'persistent') throw new Error('Guarda el proyecto en PostgreSQL antes de crear un borrador de publicación.')
      const model = await api(current, `/api/v1/consolidation/models/projects/${encodeURIComponent(current.projectId)}`, {
        method: 'POST', body: { ...details, expected_project_revision: project.version },
      })
      current.notice = 'Borrador creado. Guardar este borrador no publica una versión.'
      await reloadSavedModels(current, 0)
      await selectSavedModel(current, model)
    }),
    onVersion: (version) => run(current, 'select-model-version', async () => {
      current.savedModelVersion = await api(
        current, `/api/v1/consolidation/models/${encodeURIComponent(current.savedModel.model_id)}/versions/${version}`,
      )
    }),
    onValidate: () => run(current, 'validate-model-publication', async () => {
      const result = await api(current, `/api/v1/consolidation/models/${encodeURIComponent(current.savedModel.model_id)}/validate`, {
        method: 'POST', body: { expected_revision: current.savedModel.revision },
      })
      current.notice = result.validation.valid
        ? `Modelo validado. ${result.validation.warnings.length} advertencias requieren aceptación explícita al publicar.`
        : `Validación bloqueada con ${result.validation.blockers.length} hallazgos; no se puede publicar todavía.`
      await reloadSavedModels(current)
      await selectSavedModel(current, { model_id: current.savedModel.model_id })
    }),
    onPublish: () => run(current, 'publish-model-version', async () => {
      const warnings = current.savedModel.validation?.warnings ?? []
      const acceptWarnings = warnings.length > 0 && window.confirm(
        `La validación presenta ${warnings.length} advertencias. ¿Confirmas que las revisaste y deseas publicar una nueva versión?`,
      )
      if (warnings.length && !acceptWarnings) return
      if (!window.confirm('Se creará una versión inmutable del modelo. ¿Deseas continuar?')) return
      const published = await api(current, `/api/v1/consolidation/models/${encodeURIComponent(current.savedModel.model_id)}/publish`, {
        method: 'POST', body: { expected_revision: current.savedModel.revision, accept_warnings: acceptWarnings },
      })
      current.notice = `Publicada la versión ${published.version}; SHA-256 ${published.snapshot_sha256}.`
      await reloadSavedModels(current)
      await selectSavedModel(current, { model_id: current.savedModel.model_id })
    }),
    onArchive: () => run(current, 'archive-model', async () => {
      if (!window.confirm('El modelo dejará de estar disponible para nuevos consumos; las fuentes que ya se copiaron en Datos Lineal no se borrarán. ¿Archivar?')) return
      await api(current, `/api/v1/consolidation/models/${encodeURIComponent(current.savedModel.model_id)}/archive`, {
        method: 'POST', body: { expected_revision: current.savedModel.revision },
      })
      current.notice = 'Modelo archivado; el historial y sus versiones se conservaron.'
      current.savedModel = null
      current.savedModelVersion = null
      current.savedModelVersions = []
      await reloadSavedModels(current)
    }),
  })
}

function exportQuery(current) {
  const result = current.analyticsResult
  if (!result) return
  run(current, 'export-analytics', () => downloadFile(
    projectPath(current, `/analytics/export?expected_revision=${result.revision}`),
    { body: result.executedQuery, token: current.accessToken, companyId: current.companyId },
  ))
}

function renderResults(current) {
  const panel = element('section', 'consolidation-panel')
  panel.append(element('h2', '', 'Resultados'))
  if (!current.project) {
    panel.append(feedback('info', 'Selecciona un proyecto para consultar sus resultados.'))
    return panel
  }
  const analysis = element('section', 'data-native-card')
  const title = element('div', 'consolidation-section-heading')
  title.append(element('h3', '', 'Última consulta analítica'))
  analysis.append(title)
  const result = current.analyticsResult
  if (result) {
    title.append(button('Exportar consulta a Excel', 'data-native-button', () => exportQuery(current), { disabled: Boolean(current.busy) }))
    analysis.append(element('p', 'consolidation-note', `Vista de ${result.records.length} de ${result.total_rows} filas. La descarga incluye todos los grupos con los filtros aplicados y una hoja de totales.`))
    analysis.append(dataTable(result.columns, result.records, { wrapperClassName: 'native-table-wrap' }))
  } else {
    analysis.append(element('p', 'consolidation-note', 'Ejecuta una consulta en Análisis de Datos para ver y descargar sus resultados.'))
  }
  panel.append(analysis)
  for (const derived of [true, false]) {
    const sources = current.sources.filter(source => (source.source_kind === 'derived') === derived)
    if (!sources.length) continue
    const group = element('section', 'data-native-card')
    group.append(element('h3', '', derived ? 'Tablas transformadas y publicadas' : 'Fuentes del proyecto'))
    for (const source of sources) {
      const row = element('div', 'consolidation-source-row')
      const copy = element('div', 'consolidation-source-copy')
      copy.append(element('strong', '', source.logical_name), element('small', '', `${source.rows.toLocaleString('es-DO')} filas · ${source.columns.length} columnas`))
      row.append(copy, button('Descargar Excel', 'data-native-button data-native-button--outline', () =>
        run(current, 'export-source', () => downloadFile(projectPath(current, `/sources/${encodeURIComponent(source.source_id)}/export`),
          { method: 'GET', token: current.accessToken, companyId: current.companyId })),
      { disabled: Boolean(current.busy), ariaLabel: `Descargar Excel de ${source.logical_name}` }))
      group.append(row)
    }
    panel.append(group)
  }
  return panel
}

function renderDeferred(current) {
  const tab = tabs.find(([id]) => id === current.tab)
  const section = element('section', 'consolidation-panel')
  section.append(element('h2', '', tab?.[1] ?? 'Consolidación de Datos'))
  section.append(feedback('info', 'Esta capacidad se implementará de forma incremental después de validar la ingesta y el perfilado; no se muestran datos simulados.'))
  return section
}

function render(container) {
  if (!container) return
  const current = state
  const content = element('div', 'consolidation-module')
  syncPreview(current)
  content.append(renderHeading(), projectChooser(current))
  if (current.assistantPreview.open) content.append(previewPanel(current, () => render(current.container)))
  if (current.showProjectForm) content.append(projectForm(current))
  if (current.error) content.append(feedback('error', current.error))
  if (current.notice) content.append(feedback('success', current.notice))
  if (current.busy && current.busy !== 'inspect') content.append(feedback('info', 'Procesando…'))
  content.append(tabBar(current))
  if (!current.initialized && !current.busy) content.append(feedback('info', 'Cargando proyectos…'))
  if (current.tab === 'summary') content.append(renderSummary(current))
  else if (current.tab === 'sources') content.append(renderSources(current))
  else if (current.tab === 'profile') content.append(renderProfile(current))
  else if (current.tab === 'relationships') content.append(renderRelationships(current))
  else if (current.tab === 'model') content.append(renderModeler(current))
  else if (current.tab === 'transformations') content.append(renderTransformations(current))
  else if (current.tab === 'quality') content.append(renderQuality(current))
  else if (current.tab === 'analytics') content.append(renderAnalytics(current))
  else if (current.tab === 'mdm') content.append(renderMasterData(current))
  else if (current.tab === 'results') content.append(renderResults(current))
  else if (current.tab === 'saved') content.append(renderSavedModels(current))
  else content.append(renderDeferred(current))
  container.replaceChildren(content)
}

export function renderConsolidation(container, accessToken) {
  const scope = JSON.stringify([getDatasetOwner(), getActiveCompanyId()])
  if (state.scope !== scope || state.accessToken !== accessToken) {
    cancelPipelineForState(state)
    state.assistantPreview?.request?.abort()
    state = emptyState(scope, accessToken)
  }
  state.container = container
  bindAgent('consolidacion-datos', () => projectView(state), {
    'project-copy': openAssistantCopy,
    'edit-project-sources': () => {
      const current = state
      if (!current.assistantPreview) syncPreview(current)
      if (!current.assistantPreview || !current.container) return
      current.assistantPreview.open = true
      render(current.container)
      requestAnimationFrame(() => {
        const selection = current.container?.querySelector('.arex-project-source-selection')
        selection?.scrollIntoView({ block: 'center', behavior: 'smooth' })
        selection?.focus()
      })
    },
    'approve-semantic-measures': detail => run(state, 'approve-semantic-measures', async () => {
      await approveSemanticMeasures(state, detail)
    }),
  })
  render(container)
  if (!state.initialized) void refreshProjects(state)
}

export function disposeConsolidation() {
  state.assistantPreview?.request?.abort()
  state.assistantPreview = null
  unbindAgent()
  emit('project-context')
  state.container = null
}