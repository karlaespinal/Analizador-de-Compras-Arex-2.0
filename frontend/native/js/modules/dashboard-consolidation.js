import { button, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { requestApi } from '../services/api-client.js'
import { renderDashboardAnalyticsResult } from './consolidation-analytics.js'

const MAX_WIDGETS = 12
const visualizationOptions = [
  ['kpi', 'Tarjeta KPI'], ['table', 'Tabla'], ['bar_horizontal', 'Barras'],
  ['column', 'Columnas'], ['line', 'Línea'], ['area', 'Área'], ['grouped_bar', 'Barras agrupadas'],
]
const indicatorDomains = ['Ventas', 'Vendedores', 'Inventario', 'Compras']
const indicatorStatusLabels = {
  available: 'Disponible', requires_configuration: 'Requiere configuración',
  ambiguous: 'Ambiguo', not_available: 'No disponible',
}
const indicatorStatusOptions = [
  ['all', 'Todos los estados'], ['available', 'Disponible'],
  ['requires_configuration', 'Requiere configuración'], ['ambiguous', 'Ambiguo'],
  ['not_available', 'No disponible'],
]
const SOURCE_DISPLAY_LABELS = new Map([
  ['ventas', 'Venta'], ['inventario', 'Inventario'], ['inventarios', 'Inventario'],
  ['compra', 'Compra'], ['compras', 'Compra'], ['articulo', 'Artículo'], ['articulos', 'Artículo'],
  ['producto', 'Producto'], ['productos', 'Producto'], ['cliente', 'Cliente'], ['clientes', 'Cliente'],
  ['vendedor', 'Vendedor'], ['vendedores', 'Vendedor'], ['proveedor', 'Proveedor'], ['proveedores', 'Proveedor'],
  ['almacen', 'Almacén'], ['almacenes', 'Almacén'],
])

function displaySourceName(sourceName) {
  const cleaned = String(sourceName ?? '').trim()
    .replace(/\.(?:xlsx|xlsm|xls|csv)$/i, '')
    .replace(/^\s*\d+\s*[_\-.]+\s*/, '')
    .replace(/[_-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  if (!cleaned) return ''
  const key = cleaned.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLocaleLowerCase('es-DO')
  return SOURCE_DISPLAY_LABELS.get(key) ?? `${cleaned.charAt(0).toLocaleUpperCase('es-DO')}${cleaned.slice(1)}`
}

function displayReport(report) {
  const sourceNames = new Map()
  for (const widget of report.widgets ?? []) {
    if (widget.source_id && widget.source_name) sourceNames.set(widget.source_id, widget.source_name)
    if (widget.dimension_source_id && widget.dimension_source_name) {
      sourceNames.set(widget.dimension_source_id, widget.dimension_source_name)
    }
  }
  for (const item of [...(report.patterns ?? []), ...(report.quality_signals ?? []), ...(report.excluded ?? [])]) {
    if (item.source_id && item.source_name) sourceNames.set(item.source_id, item.source_name)
  }

  const measureNames = new Map()
  const catalog = {
    ...report.catalog,
    measures: (report.catalog?.measures ?? []).map((measure) => {
      const sourceName = sourceNames.get(measure.source_id)
      const suffix = sourceName ? ` · ${sourceName}` : ''
      if (!suffix || !measure.name.endsWith(suffix)) return measure
      const name = `${measure.name.slice(0, -suffix.length)} · ${displaySourceName(sourceName)}`
      measureNames.set(measure.name, name)
      return { ...measure, name }
    }),
  }
  const renameResultLabels = (result) => ({
    ...result,
    columns: (result.columns ?? []).map((column) => measureNames.get(column) ?? column),
    records: (result.records ?? []).map((record) => Object.fromEntries(
      Object.entries(record).map(([key, value]) => [measureNames.get(key) ?? key, value]),
    )),
    totals: Object.fromEntries(Object.entries(result.totals ?? {})
      .map(([key, value]) => [measureNames.get(key) ?? key, value])),
  })
  const renameMeasureLabel = (label) => measureNames.get(label) ?? label
  const renameSourceLabel = (label) => {
    let display = label
    for (const sourceName of sourceNames.values()) {
      if (sourceName) display = display.split(sourceName).join(displaySourceName(sourceName))
    }
    return display
  }

  return {
    ...report,
    catalog,
    widgets: (report.widgets ?? []).map((widget) => ({
      ...widget,
      title: renameSourceLabel(renameMeasureLabel(widget.title)),
      source_name: displaySourceName(widget.source_name),
      dimension_source_name: displaySourceName(widget.dimension_source_name),
      result: renameResultLabels(widget.result ?? {}),
    })),
    patterns: (report.patterns ?? []).map((pattern) => ({
      ...pattern,
      source_name: displaySourceName(pattern.source_name),
      measure_name: renameMeasureLabel(pattern.measure_name),
    })),
    quality_signals: (report.quality_signals ?? []).map((signal) => ({
      ...signal,
      source_name: displaySourceName(signal.source_name),
    })),
    excluded: (report.excluded ?? []).map((item) => ({
      ...item,
      source_name: displaySourceName(item.source_name),
    })),
  }
}

function emptyState() {
  return {
    projects: [], projectId: '', project: null, catalog: null, catalogRevision: null, savedQueries: [],
    measureIds: [], dimensionId: '', visualization: 'kpi', widgetTitle: '', savedQueryId: '',
    widgets: [], automaticReport: null, automaticReportBusy: false, automaticReportError: '',
    indicatorAvailability: null, indicatorBusy: false, indicatorError: '', indicatorDomain: 'Ventas',
    indicatorStatus: 'all', indicatorTemplateId: '', indicatorCandidateId: '', indicatorDimensionId: '',
    indicatorVisualization: 'table', indicatorWidgets: [], indicatorRunning: false,
    indicatorDrafts: [], indicatorDraftId: '', indicatorDraftName: '', indicatorDraftBusy: false, indicatorDraftError: '',
    loading: false, running: false, error: '', notice: '', generation: 0,
  }
}

export function createDashboardConsolidation(token) {
  const state = emptyState()
  let host = null
  let disposed = false

  const api = (path, options = {}) => requestApi(path, { ...options, token })

  function dispose() {
    disposed = true
    state.generation += 1
    window.removeEventListener('arex:active-company-changed', onCompanyChanged)
  }

  function onCompanyChanged() {
    const generation = state.generation + 1
    Object.assign(state, emptyState())
    state.generation = generation
    render()
    void loadProjects()
  }

  async function loadProjects() {
    const generation = ++state.generation
    state.loading = true
    state.error = ''
    render()
    try {
      const payload = await api('/api/v1/consolidation/projects')
      if (disposed || generation !== state.generation) return
      state.projects = (payload.projects ?? []).filter((project) => project.storage_mode === 'persistent')
      if (!state.projects.some((project) => project.project_id === state.projectId)) {
        state.projectId = ''
        state.project = null
        state.catalog = null
        state.catalogRevision = null
        state.savedQueries = []
        state.widgets = []
        state.automaticReport = null
        state.indicatorAvailability = null
        state.indicatorWidgets = []
        state.indicatorDrafts = []
        state.indicatorDraftId = ''
      }
      state.notice = ''
    } catch (error) {
      if (!disposed && generation === state.generation) state.error = error instanceof Error ? error.message : 'No se pudieron cargar los proyectos de Consolidación.'
    } finally {
      if (!disposed && generation === state.generation) {
        state.loading = false
        render()
      }
    }
  }

  async function loadProject(projectId) {
    const generation = ++state.generation
    state.projectId = projectId
    state.project = state.projects.find((item) => item.project_id === projectId) ?? null
    state.catalog = null
    state.catalogRevision = null
    state.savedQueries = []
    state.widgets = []
    state.automaticReport = null
    state.automaticReportBusy = false
    state.automaticReportError = ''
    state.indicatorAvailability = null
    state.indicatorBusy = false
    state.indicatorError = ''
    state.indicatorTemplateId = ''
    state.indicatorCandidateId = ''
    state.indicatorDimensionId = ''
    state.indicatorWidgets = []
    state.indicatorRunning = false
    state.indicatorDrafts = []
    state.indicatorDraftId = ''
    state.indicatorDraftName = ''
    state.indicatorDraftBusy = false
    state.indicatorDraftError = ''
    state.measureIds = []
    state.dimensionId = ''
    state.savedQueryId = ''
    state.widgetTitle = ''
    state.visualization = 'kpi'
    state.loading = true
    state.error = ''
    state.notice = ''
    render()
    if (!projectId) {
      state.loading = false
      render()
      return
    }
    try {
      const base = `/api/v1/consolidation/projects/${encodeURIComponent(projectId)}/analytics`
      const [catalogPayload, queryPayload] = await Promise.all([
        api(`${base}/catalog`), api(`${base}/saved-queries`),
      ])
      if (disposed || generation !== state.generation) return
      if (catalogPayload.revision !== queryPayload.revision) {
        throw new Error('El catálogo cambió durante la carga. Actualiza el origen y vuelve a intentarlo.')
      }
      state.catalog = catalogPayload.catalog
      state.catalogRevision = catalogPayload.revision
      state.savedQueries = queryPayload.queries ?? []
      state.measureIds = activeMeasures().slice(0, 1).map((measure) => measure.measure_id)
      state.dimensionId = ''
      state.savedQueryId = state.savedQueries[0]?.query_id ?? ''
      void loadIndicatorDrafts(projectId, generation, state.catalogRevision)
      void loadAutomaticReport(projectId, generation, state.catalogRevision)
      void loadIndicatorAvailability(projectId, generation, state.catalogRevision)
    } catch (error) {
      if (!disposed && generation === state.generation) state.error = error instanceof Error ? error.message : 'No se pudo cargar el catálogo de Consolidación.'
    } finally {
      if (!disposed && generation === state.generation) {
        state.loading = false
        render()
      }
    }
  }

  function activeMeasures() {
    return (state.catalog?.measures ?? []).filter((measure) => measure.active !== false && measure.governance?.lifecycle_status !== 'archived')
  }

  async function loadAutomaticReport(projectId = state.projectId, generation = state.generation, revision = state.catalogRevision) {
    if (!projectId || revision === null) return
    state.automaticReport = null
    state.automaticReportError = ''
    state.automaticReportBusy = true
    render()
    try {
      const base = `/api/v1/consolidation/projects/${encodeURIComponent(projectId)}/analytics`
      const report = await api(`${base}/auto-report`, { method: 'POST' })
      if (disposed || generation !== state.generation || projectId !== state.projectId) return
      if (report.revision !== revision || state.catalogRevision !== revision) {
        throw new Error('El proyecto cambió durante el informe automático. Vuelve a seleccionar el proyecto para usar la revisión vigente.')
      }
      state.automaticReport = report
    } catch (error) {
      if (!disposed && generation === state.generation && projectId === state.projectId) {
        state.automaticReportError = error instanceof Error ? error.message : 'No se pudo calcular el borrador automático.'
      }
    } finally {
      if (!disposed && generation === state.generation && projectId === state.projectId) {
        state.automaticReportBusy = false
        render()
      }
    }
  }

  async function loadIndicatorAvailability(projectId = state.projectId, generation = state.generation,
    revision = state.catalogRevision) {
    if (!projectId || revision === null) return
    state.indicatorAvailability = null
    state.indicatorError = ''
    state.indicatorBusy = true
    state.indicatorWidgets = []
    render()
    try {
      const base = `/api/v1/consolidation/projects/${encodeURIComponent(projectId)}/analytics`
      const evaluation = await api(`${base}/indicators`)
      if (disposed || generation !== state.generation || projectId !== state.projectId) return
      if (evaluation.revision !== revision || state.catalogRevision !== revision) {
        throw new Error('Las fuentes o el catálogo cambiaron durante la evaluación. Recarga el proyecto para usar la revisión vigente.')
      }
      if (state.indicatorWidgets.some((item) => item.revision !== evaluation.revision)) state.indicatorWidgets = []
      state.indicatorAvailability = evaluation
      const initialTemplate = (evaluation.templates ?? []).find((item) => item.category === state.indicatorDomain)
        ?? evaluation.templates?.[0]
      state.indicatorTemplateId = initialTemplate?.id ?? ''
      state.indicatorCandidateId = initialTemplate?.candidates?.[0]?.candidate_id ?? ''
      state.indicatorDimensionId = initialTemplate?.candidates?.[0]?.default_dimension_id ?? ''
    } catch (error) {
      if (!disposed && generation === state.generation && projectId === state.projectId) {
        state.indicatorError = error instanceof Error ? error.message : 'No se pudo evaluar la disponibilidad de KPIs.'
      }
    } finally {
      if (!disposed && generation === state.generation && projectId === state.projectId) {
        state.indicatorBusy = false
        render()
      }
    }
  }

  async function loadIndicatorDrafts(projectId = state.projectId, generation = state.generation,
    revision = state.catalogRevision) {
    if (!projectId || revision === null) return
    state.indicatorDraftBusy = true
    state.indicatorDraftError = ''
    render()
    try {
      const path = `/api/v1/consolidation/projects/${encodeURIComponent(projectId)}/analytics/indicator-drafts`
      const payload = await api(path)
      if (disposed || generation !== state.generation || projectId !== state.projectId) return
      state.indicatorDrafts = payload.items ?? []
      if (payload.project_revision !== revision || state.catalogRevision !== revision) {
        state.indicatorDraftError = 'El proyecto cambió mientras se cargaban los borradores. Actualiza la lista.'
      }
      if (!state.indicatorDrafts.some((item) => item.draft_id === state.indicatorDraftId)) {
        state.indicatorDraftId = state.indicatorDrafts[0]?.draft_id ?? ''
      }
      const selected = state.indicatorDrafts.find((item) => item.draft_id === state.indicatorDraftId)
      if (selected) state.indicatorDraftName = selected.name
    } catch (error) {
      if (!disposed && generation === state.generation && projectId === state.projectId) {
        state.indicatorDraftError = error instanceof Error ? error.message : 'No se pudieron cargar los borradores KPI.'
      }
    } finally {
      if (!disposed && generation === state.generation && projectId === state.projectId) {
        state.indicatorDraftBusy = false
        render()
      }
    }
  }

  async function saveIndicatorDraft(updateSelected = false) {
    if (!state.projectId || !state.indicatorWidgets.length || state.indicatorDraftBusy) return
    const revision = state.catalogRevision
    if (revision === null || state.indicatorWidgets.some((item) => item.revision !== revision)) {
      state.indicatorDraftError = 'Los resultados pertenecen a otra revisión. Vuelve a ejecutar los KPIs antes de guardar.'
      render()
      return
    }
    const items = state.indicatorWidgets.map((item) => item.draftConfig).filter(Boolean)
    if (!items.length || items.length !== state.indicatorWidgets.length) {
      state.indicatorDraftError = 'No se pudo preparar la configuración segura de los KPIs seleccionados.'
      render()
      return
    }
    const name = state.indicatorDraftName.trim() || `KPIs · ${new Date().toLocaleDateString('es-DO')}`
    const selected = state.indicatorDrafts.find((item) => item.draft_id === state.indicatorDraftId)
    const shouldUpdate = updateSelected && selected
    const base = `/api/v1/consolidation/projects/${encodeURIComponent(state.projectId)}/analytics/indicator-drafts`
    const path = shouldUpdate ? `${base}/${encodeURIComponent(selected.draft_id)}` : base
    const body = {
      expected_project_revision: revision,
      name,
      items,
      ...(shouldUpdate ? { expected_draft_revision: selected.revision } : {}),
    }
    state.indicatorDraftBusy = true
    state.indicatorDraftError = ''
    render()
    try {
      const result = await api(path, { method: shouldUpdate ? 'PUT' : 'POST', body })
      if (disposed || state.projectId !== result.project_id || state.catalogRevision !== revision) return
      state.indicatorDrafts = shouldUpdate
        ? state.indicatorDrafts.map((item) => item.draft_id === result.draft_id ? result : item)
        : [result, ...state.indicatorDrafts].slice(0, 25)
      state.indicatorDraftId = result.draft_id
      state.indicatorDraftName = result.name
      state.notice = result.stale
        ? 'El borrador se guardó, pero el proyecto cambió durante la operación; aparece como obsoleto.'
        : 'KPIs guardados como borrador privado. Al abrirlos se recalcularán; no se certificaron ni publicaron.'
    } catch (error) {
      if (!disposed) state.indicatorDraftError = error instanceof Error ? error.message : 'No se pudo guardar el borrador KPI.'
    } finally {
      if (!disposed) {
        state.indicatorDraftBusy = false
        render()
      }
    }
  }

  async function openIndicatorDraft(draft) {
    if (!draft || draft.stale || state.indicatorRunning || state.indicatorDraftBusy) return
    const generation = state.generation
    const projectId = state.projectId
    const expectedRevision = state.catalogRevision
    if (draft.project_revision !== expectedRevision) {
      state.indicatorDraftError = 'Este borrador corresponde a una revisión anterior. Actualízalo con KPIs vigentes antes de abrirlo.'
      void loadIndicatorDrafts(projectId, generation, expectedRevision)
      render()
      return
    }
    state.indicatorRunning = true
    state.indicatorDraftError = ''
    state.indicatorError = ''
    render()
    try {
      const base = `/api/v1/consolidation/projects/${encodeURIComponent(projectId)}/analytics`
      const current = await api(`${base}/catalog`)
      if (disposed || generation !== state.generation || projectId !== state.projectId) return
      if (current.revision !== expectedRevision) throw new Error('El proyecto cambió; este borrador ya no es vigente.')
      const calculated = []
      for (const item of draft.definition?.items ?? []) {
        const result = await api(`${base}/indicators/execute`, {
          method: 'POST',
          body: {
            expected_revision: expectedRevision,
            candidate_id: item.candidate_id,
            dimension_id: item.dimension_id,
            visualization: item.visualization,
          },
        })
        if (disposed || generation !== state.generation || projectId !== state.projectId) return
        if (result.revision !== expectedRevision) throw new Error('La revisión cambió durante la recuperación; no se mostrarán resultados parciales.')
        calculated.push({ ...result, draftConfig: item })
      }
      if (!calculated.length) throw new Error('El borrador no contiene KPIs que puedan recalcularse.')
      state.indicatorWidgets = calculated
      state.indicatorDraftId = draft.draft_id
      state.indicatorDraftName = draft.name
      state.notice = `Borrador «${draft.name}» abierto y recalculado para la revisión ${expectedRevision}; los resultados siguen sin certificación.`
    } catch (error) {
      if (!disposed && generation === state.generation && projectId === state.projectId) {
        state.indicatorDraftError = error instanceof Error ? error.message : 'No se pudo recalcular el borrador KPI.'
        state.indicatorWidgets = []
      }
    } finally {
      if (!disposed && generation === state.generation && projectId === state.projectId) {
        state.indicatorRunning = false
        render()
        if (state.indicatorDraftError) void loadIndicatorDrafts(projectId, generation, state.catalogRevision)
      }
    }
  }

  async function deleteIndicatorDraft(draft) {
    if (!draft || state.indicatorDraftBusy) return
    const projectId = state.projectId
    const generation = state.generation
    state.indicatorDraftBusy = true
    state.indicatorDraftError = ''
    render()
    try {
      const path = `/api/v1/consolidation/projects/${encodeURIComponent(projectId)}/analytics/indicator-drafts/${encodeURIComponent(draft.draft_id)}?expected_revision=${draft.revision}`
      await api(path, { method: 'DELETE' })
      if (disposed || generation !== state.generation || projectId !== state.projectId) return
      state.indicatorDrafts = state.indicatorDrafts.filter((item) => item.draft_id !== draft.draft_id)
      if (state.indicatorDraftId === draft.draft_id) state.indicatorDraftId = state.indicatorDrafts[0]?.draft_id ?? ''
      state.notice = `Se eliminó el borrador «${draft.name}».`
    } catch (error) {
      if (!disposed && generation === state.generation && projectId === state.projectId) {
        state.indicatorDraftError = error instanceof Error ? error.message : 'No se pudo eliminar el borrador KPI.'
      }
    } finally {
      if (!disposed && generation === state.generation && projectId === state.projectId) {
        state.indicatorDraftBusy = false
        render()
      }
    }
  }

  function selectedIndicatorTemplate() {
    return (state.indicatorAvailability?.templates ?? []).find((item) => item.id === state.indicatorTemplateId) ?? null
  }

  function selectedIndicatorCandidate(template = selectedIndicatorTemplate()) {
    return (template?.candidates ?? []).find((item) => item.candidate_id === state.indicatorCandidateId)
      ?? template?.candidates?.[0] ?? null
  }

  function templatesForCurrentIndicatorView() {
    return (state.indicatorAvailability?.templates ?? []).filter((template) => {
      const inDomain = template.category === state.indicatorDomain
      const inStatus = state.indicatorStatus === 'all' || template.status === state.indicatorStatus
      return inDomain && inStatus
    })
  }

  function setIndicatorTemplate(templateId) {
    state.indicatorTemplateId = templateId
    const template = selectedIndicatorTemplate()
    const candidate = template?.candidates?.[0]
    state.indicatorCandidateId = candidate?.candidate_id ?? ''
    state.indicatorDimensionId = candidate?.default_dimension_id ?? ''
    render()
  }

  function setIndicatorDomain(domain) {
    state.indicatorDomain = domain
    const template = templatesForCurrentIndicatorView()[0]
    state.indicatorTemplateId = template?.id ?? ''
    const candidate = template?.candidates?.[0]
    state.indicatorCandidateId = candidate?.candidate_id ?? ''
    state.indicatorDimensionId = candidate?.default_dimension_id ?? ''
    render()
  }

  function renderProjectControls(workspace) {
    const projectOptions = state.projects.map((project) => ({
      value: project.project_id, label: `${project.name} · v${project.version}`,
    }))
    const projectSelect = selectInput('dashboard-consolidation-project', projectOptions, state.projectId, {
      placeholder: state.loading && !state.projects.length ? 'Cargando proyectos…' : 'Selecciona un proyecto persistente',
    })
    projectSelect.disabled = state.loading || state.running
    projectSelect.addEventListener('change', () => void loadProject(projectSelect.value))
    const reload = button(state.loading ? 'Cargando…' : 'Actualizar proyectos', 'data-native-button data-native-button--outline',
      () => void loadProjects(), { disabled: state.loading || state.running })
    workspace.append(field('Proyecto de Consolidación', projectSelect), reload)
  }

  function renderBuilder(workspace) {
    const measures = activeMeasures()
    const dimensions = state.catalog?.dimensions ?? []
    if (!measures.length) {
      workspace.append(feedback('warning', 'Este proyecto no tiene medidas activas en su catálogo semántico. Configura medidas o indicadores en Consolidación de Datos; el Dashboard no inventa KPIs.'))
      return
    }

    const builder = element('section', 'dashboard-intelligence-builder dashboard-consolidation-builder')
    builder.append(element('h2', '', 'Agregar análisis al Dashboard'))
    const controls = element('div', 'dashboard-intelligence-builder-controls')
    const measureSelect = selectInput('dashboard-consolidation-measures', measures.map((measure) => ({
      value: measure.measure_id,
      label: `${measure.name}${measure.currency ? ` · ${measure.currency}` : measure.unit ? ` · ${measure.unit}` : ''}`,
    })), state.measureIds[0] ?? '')
    measureSelect.multiple = true
    measureSelect.size = Math.min(5, Math.max(2, measures.length))
    for (const option of measureSelect.options) option.selected = state.measureIds.includes(option.value)
    measureSelect.addEventListener('change', () => {
      state.measureIds = Array.from(measureSelect.selectedOptions, (option) => option.value)
    })

    const dimensionSelect = selectInput('dashboard-consolidation-dimension', [
      { value: '', label: 'Sin agrupación' },
      ...dimensions.map((dimension) => ({ value: dimension.dimension_id, label: dimension.name })),
    ], state.dimensionId)
    dimensionSelect.addEventListener('change', () => { state.dimensionId = dimensionSelect.value })

    const visualizationSelect = selectInput('dashboard-consolidation-visualization', visualizationOptions.map(([value, label]) => ({ value, label })), state.visualization)
    visualizationSelect.addEventListener('change', () => { state.visualization = visualizationSelect.value })
    const titleInput = textInput({ name: 'dashboard-consolidation-title', value: state.widgetTitle,
      placeholder: 'Título opcional del indicador', maxLength: 120 })
    titleInput.addEventListener('input', () => { state.widgetTitle = titleInput.value })
    controls.append(field('Medidas semánticas', measureSelect), field('Agrupar por', dimensionSelect),
      field('Visualización', visualizationSelect), field('Título', titleInput))
    builder.append(controls)
    builder.append(button(state.running ? 'Ejecutando…' : 'Agregar análisis al Dashboard', 'data-native-button', () => {
      void addConfiguredWidget()
    }, { disabled: state.running || state.loading || !state.measureIds.length
      || state.widgets.length + state.indicatorWidgets.length >= MAX_WIDGETS }))
    builder.append(element('small', 'dashboard-intelligence-muted',
      `${state.widgets.length + state.indicatorWidgets.length} de ${MAX_WIDGETS} elementos · cálculo ejecutado por el motor analítico de Consolidación.`))

    if (state.savedQueries.length) {
      const savedControls = element('div', 'dashboard-intelligence-saved-controls')
      const savedSelect = selectInput('dashboard-consolidation-saved-query', state.savedQueries.map((query) => ({
        value: query.query_id, label: query.name,
      })), state.savedQueryId)
      savedSelect.addEventListener('change', () => { state.savedQueryId = savedSelect.value })
      savedControls.append(field('Consulta guardada en Consolidación', savedSelect), button(
        'Agregar consulta guardada', 'data-native-button data-native-button--outline', () => void addSavedWidget(),
        { disabled: state.running || state.loading || state.widgets.length >= MAX_WIDGETS },
      ))
      builder.append(savedControls)
    }
    workspace.append(builder)
  }

  function queryForCurrentBuilder() {
    const dimensionIds = state.dimensionId ? [state.dimensionId] : []
    const type = state.visualization
    return {
      fact_source_id: null,
      dimension_ids: dimensionIds,
      measure_ids: [...state.measureIds],
      filters: [],
      time_context: null,
      rolling_window: null,
      sort_by: [],
      matrix: null,
      visualization: {
        type,
        dimension_id: dimensionIds[0] ?? null,
        measure_id: state.measureIds[0] ?? null,
        trend_direction: 'neutral',
      },
      include_subtotals: false,
      share_scope: null,
      share_measure_id: null,
      drill_context: null,
      offset: 0,
      limit: 100,
    }
  }

  async function addConfiguredWidget() {
    if (!state.measureIds.length || state.widgets.length + state.indicatorWidgets.length >= MAX_WIDGETS) return
    const measures = activeMeasures().filter((measure) => state.measureIds.includes(measure.measure_id))
    if (measures.length !== state.measureIds.length) {
      state.error = 'Una medida seleccionada ya no está disponible. Actualiza el catálogo antes de continuar.'
      render()
      return
    }
    const query = queryForCurrentBuilder()
    const dimension = (state.catalog?.dimensions ?? []).find((item) => item.dimension_id === state.dimensionId)
    if (!dimension && !['table', 'kpi'].includes(state.visualization)) {
      state.error = 'Selecciona una dimensión para crear este tipo de gráfico.'
      render()
      return
    }
    const title = state.widgetTitle.trim() || [measures.map((item) => item.name).join(' · '), dimension?.name].filter(Boolean).join(' por ')
    await runWidget(query, title)
  }

  async function addSavedWidget() {
    const saved = state.savedQueries.find((item) => item.query_id === state.savedQueryId)
    if (!saved) return
    await runWidget(saved.query, saved.name)
  }

  async function runWidget(query, title) {
    if (!state.projectId || !state.catalog || state.widgets.length + state.indicatorWidgets.length >= MAX_WIDGETS) return
    const generation = state.generation
    state.running = true
    state.error = ''
    state.notice = ''
    render()
    try {
      const base = `/api/v1/consolidation/projects/${encodeURIComponent(state.projectId)}/analytics`
      const currentCatalog = await api(`${base}/catalog`)
      if (disposed || generation !== state.generation) return
      if (currentCatalog.revision !== state.catalogRevision) {
        state.catalog = currentCatalog.catalog
        state.catalogRevision = currentCatalog.revision
        state.widgets = []
        state.indicatorAvailability = null
        state.indicatorWidgets = []
        state.measureIds = activeMeasures().slice(0, 1).map((measure) => measure.measure_id)
        state.dimensionId = ''
        void loadIndicatorAvailability(state.projectId, generation, currentCatalog.revision)
        throw new Error('El proyecto cambió desde que se cargó. Se actualizó el catálogo; revisa las medidas y ejecuta de nuevo.')
      }
      const result = await api(`${base}/query`, { method: 'POST', body: query })
      if (disposed || generation !== state.generation) return
      if (result.revision !== state.catalogRevision) {
        state.widgets = []
        throw new Error('La revisión analizada cambió durante la consulta. Ejecuta de nuevo para cargar resultados vigentes.')
      }
      state.widgets.push({ widgetId: globalThis.crypto?.randomUUID?.() ?? `widget-${Date.now()}`, title, query, result })
      state.notice = 'El análisis se agregó con resultados de la revisión actual del proyecto.'
    } catch (error) {
      if (!disposed && generation === state.generation) state.error = error instanceof Error ? error.message : 'No se pudo ejecutar el análisis de Consolidación.'
    } finally {
      if (!disposed && generation === state.generation) {
        state.running = false
        render()
      }
    }
  }

  async function runAvailableIndicator(candidate, dimensionId, visualization) {
    if (!candidate || !state.indicatorAvailability || state.indicatorRunning
        || state.widgets.length + state.indicatorWidgets.length >= MAX_WIDGETS) return
    const generation = state.generation
    const projectId = state.projectId
    const expectedRevision = state.indicatorAvailability.revision
    state.indicatorRunning = true
    state.indicatorError = ''
    render()
    try {
      const base = `/api/v1/consolidation/projects/${encodeURIComponent(projectId)}/analytics`
      const latest = await api(`${base}/catalog`)
      if (disposed || generation !== state.generation || projectId !== state.projectId) return
      if (latest.revision !== expectedRevision || state.catalogRevision !== expectedRevision) {
        state.catalog = latest.catalog
        state.catalogRevision = latest.revision
        state.indicatorAvailability = null
        state.indicatorWidgets = []
        throw new Error('El proyecto cambió. Se descartó la evaluación anterior; vuelve a cargar los KPIs disponibles.')
      }
      const result = await api(`${base}/indicators/execute`, {
        method: 'POST',
        body: {
          expected_revision: expectedRevision,
          candidate_id: candidate.candidate_id,
          dimension_id: dimensionId || null,
          visualization,
        },
      })
      if (disposed || generation !== state.generation || projectId !== state.projectId) return
      if (result.revision !== expectedRevision || state.indicatorAvailability?.revision !== expectedRevision) {
        state.indicatorAvailability = null
        state.indicatorWidgets = []
        throw new Error('El proyecto cambió durante el cálculo. Se descartó el resultado y debes actualizar los KPIs.')
      }
      state.indicatorWidgets.push({
        ...result,
        draftConfig: {
          candidate_id: result.candidate_id,
          dimension_id: result.dimension?.dimension_id ?? null,
          visualization,
        },
      })
      state.indicatorDraftId = ''
      state.notice = 'El KPI se calculó y agregó temporalmente. Puedes guardarlo como borrador para reabrirlo.'
    } catch (error) {
      if (!disposed && generation === state.generation && projectId === state.projectId) {
        state.indicatorError = error instanceof Error ? error.message : 'No se pudo ejecutar el KPI seleccionado.'
        if (!state.indicatorAvailability) void loadIndicatorAvailability(projectId, generation, state.catalogRevision)
      }
    } finally {
      if (!disposed && generation === state.generation && projectId === state.projectId) {
        state.indicatorRunning = false
        render()
      }
    }
  }

  function renderWidgets(workspace) {
    if (!state.widgets.length) return
    const board = element('section', 'dashboard-intelligence-results dashboard-consolidation-results')
    board.append(element('h2', '', 'Resultados del proyecto'))
    for (const [index, widget] of state.widgets.entries()) {
      const card = element('article', 'dashboard-consolidation-widget')
      const heading = element('div', 'dashboard-intelligence-result-heading')
      heading.append(element('h3', '', widget.title), element('span', '', `Revisión ${widget.result.revision} · ${widget.result.total_rows} grupos`))
      heading.append(button('Quitar', 'data-native-button data-native-button--outline', () => {
        state.widgets.splice(index, 1)
        render()
      }))
      card.append(heading)
      card.append(renderDashboardAnalyticsResult(widget.result, state.catalog, widget.query))
      if (widget.result.total_rows > widget.result.records.length) {
        card.append(feedback('warning', `Se muestran ${widget.result.records.length} de ${widget.result.total_rows} filas de esta consulta. El motor calcula los totales sobre su alcance completo.`))
      }
      board.append(card)
    }
    workspace.append(board)
  }

  function renderAvailableIndicatorResults(workspace) {
    if (!state.indicatorWidgets.length) return
    const board = element('section', 'dashboard-intelligence-results dashboard-consolidation-results dashboard-consolidation-kpi-results')
    board.append(element('h2', '', 'KPIs seleccionados · resultados no certificados'))
    const draftActions = element('div', 'dashboard-consolidation-indicator-draft-actions')
    const nameInput = textInput({
      name: 'dashboard-consolidation-indicator-draft-name', value: state.indicatorDraftName,
      placeholder: 'Nombre del borrador KPI', maxLength: 120,
    })
    nameInput.addEventListener('input', () => { state.indicatorDraftName = nameInput.value })
    draftActions.append(field('Nombre del borrador', nameInput))
    draftActions.append(button(state.indicatorDraftBusy ? 'Guardando…' : 'Guardar como borrador',
      'data-native-button', () => void saveIndicatorDraft(false),
      { disabled: state.indicatorDraftBusy || state.indicatorRunning }))
    const selectedDraft = state.indicatorDrafts.find((item) => item.draft_id === state.indicatorDraftId)
    if (selectedDraft) {
      draftActions.append(button(state.indicatorDraftBusy ? 'Actualizando…' : 'Actualizar borrador seleccionado',
        'data-native-button data-native-button--outline', () => void saveIndicatorDraft(true),
        { disabled: state.indicatorDraftBusy || state.indicatorRunning }))
    }
    board.append(draftActions)
    if (state.indicatorDraftError) board.append(feedback('warning', state.indicatorDraftError))
    for (const [index, item] of state.indicatorWidgets.entries()) {
      const card = element('article', 'dashboard-consolidation-widget dashboard-consolidation-kpi-result')
      const dimensionName = item.dimension?.name ? ` por ${item.dimension.name}` : ''
      const heading = element('div', 'dashboard-intelligence-result-heading')
      heading.append(
        element('h3', '', `${item.template.name}${dimensionName}`),
        element('span', '', `${displaySourceName(item.measure?.name?.split(' · ').at(-1) ?? '') || 'Proyecto'} · revisión ${item.revision} · no certificado`),
        button('Quitar', 'data-native-button data-native-button--outline', () => {
          state.indicatorWidgets.splice(index, 1)
          render()
        }),
      )
      card.append(heading)
      card.append(renderDashboardAnalyticsResult(item.result, item.catalog, item.query))
      if (item.reconciliation?.status === 'matched') {
        card.append(feedback('success', `Los grupos concilian con el total general (${item.reconciliation.grand_total}).`))
      }
      for (const warning of item.warnings ?? []) card.append(feedback('info', warning))
      board.append(card)
    }
    workspace.append(board)
  }

  function renderIndicatorDrafts(workspace) {
    const section = element('section', 'dashboard-consolidation-indicator-drafts')
    const heading = element('div', 'dashboard-intelligence-result-heading')
    heading.append(element('h2', '', 'Borradores KPI guardados'))
    heading.append(button(state.indicatorDraftBusy ? 'Cargando…' : 'Actualizar lista',
      'data-native-button data-native-button--outline',
      () => void loadIndicatorDrafts(),
      { disabled: state.indicatorDraftBusy || state.loading || state.indicatorRunning }))
    section.append(heading)
    section.append(element('p', 'dashboard-intelligence-muted',
      'Se guardan configuraciones, no cifras históricas. Al abrir un borrador, AREX vuelve a ejecutar los KPIs en la revisión vigente; no se certifican ni publican.'))
    if (state.indicatorDraftError) section.append(feedback('warning', state.indicatorDraftError))
    if (state.indicatorDraftBusy && !state.indicatorDrafts.length) {
      section.append(feedback('info', 'Cargando los borradores del proyecto…'))
      workspace.append(section)
      return
    }
    if (!state.indicatorDrafts.length) {
      section.append(feedback('info', 'Todavía no hay borradores KPI guardados para este proyecto.'))
      workspace.append(section)
      return
    }
    const draftSelect = selectInput('dashboard-consolidation-indicator-draft', state.indicatorDrafts.map((draft) => ({
      value: draft.draft_id,
      label: `${draft.name} · ${draft.stale ? 'obsoleto' : 'vigente'} · revisión ${draft.project_revision}`,
    })), state.indicatorDraftId)
    draftSelect.addEventListener('change', () => {
      state.indicatorDraftId = draftSelect.value
      const selected = state.indicatorDrafts.find((item) => item.draft_id === state.indicatorDraftId)
      if (selected) state.indicatorDraftName = selected.name
      render()
    })
    section.append(field('Borrador', draftSelect))
    const selected = state.indicatorDrafts.find((item) => item.draft_id === state.indicatorDraftId)
    if (selected) {
      const stale = selected.stale || selected.project_revision !== state.catalogRevision
      section.append(feedback(stale ? 'warning' : 'info', stale
        ? `Obsoleto: se guardó para la revisión ${selected.project_revision}; el proyecto está en la ${state.catalogRevision}. No se ejecutarán esos KPIs hasta guardar una configuración actualizada.`
        : `${selected.definition?.items?.length ?? 0} KPIs · revisión ${selected.project_revision} · borrador privado, no certificado.`))
      const controls = element('div', 'dashboard-consolidation-indicator-draft-actions')
      controls.append(button(state.indicatorRunning ? 'Recalculando…' : 'Abrir y recalcular',
        'data-native-button', () => void openIndicatorDraft(selected),
        { disabled: stale || state.indicatorRunning || state.indicatorDraftBusy || state.loading }))
      controls.append(button(state.indicatorDraftBusy ? 'Eliminando…' : 'Eliminar borrador',
        'data-native-button data-native-button--outline', () => void deleteIndicatorDraft(selected),
        { disabled: state.indicatorDraftBusy || state.indicatorRunning }))
      section.append(controls)
    }
    workspace.append(section)
  }

  function renderIndicatorSelector(workspace) {
    const section = element('section', 'dashboard-consolidation-kpi-selector')
    const heading = element('div', 'dashboard-intelligence-result-heading')
    heading.append(element('h2', '', 'KPIs disponibles para este proyecto'))
    heading.append(button(state.indicatorBusy ? 'Evaluando…' : 'Actualizar disponibilidad',
      'data-native-button data-native-button--outline',
      () => void loadIndicatorAvailability(),
      { disabled: state.indicatorBusy || state.indicatorRunning || state.loading || state.running }))
    section.append(heading)
    section.append(element('p', 'dashboard-intelligence-muted',
      'AREX evalúa las 57 plantillas con las fuentes, medidas, relaciones, unidades y revisión actuales. Solo los planes aceptados por el motor se pueden ejecutar.'))
    if (state.indicatorBusy) {
      section.append(feedback('info', 'Evaluando las plantillas con el motor analítico…'))
      workspace.append(section)
      return
    }
    if (state.indicatorError) section.append(feedback('warning', state.indicatorError))
    if (!state.indicatorAvailability) {
      if (!state.indicatorError) section.append(feedback('info', 'La evaluación de KPIs aún no está disponible.'))
      workspace.append(section)
      return
    }
    if (state.indicatorAvailability.revision !== state.catalogRevision) {
      state.indicatorAvailability = null
      state.indicatorWidgets = []
      section.append(feedback('warning', 'La evaluación pertenece a una revisión anterior. Actualiza la disponibilidad antes de continuar.'))
      workspace.append(section)
      return
    }

    const tabs = element('div', 'dashboard-consolidation-kpi-domains')
    tabs.setAttribute('role', 'group')
    tabs.setAttribute('aria-label', 'Dominio de indicadores')
    for (const domain of indicatorDomains) {
      const tab = button(domain, `data-native-button ${state.indicatorDomain === domain ? '' : 'data-native-button--outline'}`,
        () => setIndicatorDomain(domain))
      tab.setAttribute('aria-pressed', String(state.indicatorDomain === domain))
      tabs.append(tab)
    }
    section.append(tabs)

    const filters = element('div', 'dashboard-consolidation-kpi-filters')
    const statusSelect = selectInput('dashboard-consolidation-kpi-status', indicatorStatusOptions.map(([value, label]) => ({ value, label })), state.indicatorStatus)
    statusSelect.addEventListener('change', () => {
      state.indicatorStatus = statusSelect.value
      const first = templatesForCurrentIndicatorView()[0]
      state.indicatorTemplateId = first?.id ?? ''
      const candidate = first?.candidates?.[0]
      state.indicatorCandidateId = candidate?.candidate_id ?? ''
      state.indicatorDimensionId = candidate?.default_dimension_id ?? ''
      render()
    })
    filters.append(field('Disponibilidad', statusSelect))
    section.append(filters)

    const visibleTemplates = templatesForCurrentIndicatorView()
    if (!visibleTemplates.length) {
      section.append(feedback('info', 'No hay plantillas de este dominio con el estado seleccionado. Prueba otro filtro; Finanzas y Planificación todavía no forman parte de esta vista.'))
      workspace.append(section)
      return
    }
    if (!visibleTemplates.some((item) => item.id === state.indicatorTemplateId)) {
      state.indicatorTemplateId = visibleTemplates[0].id
      state.indicatorCandidateId = visibleTemplates[0].candidates?.[0]?.candidate_id ?? ''
      state.indicatorDimensionId = visibleTemplates[0].candidates?.[0]?.default_dimension_id ?? ''
    }
    const templateSelect = selectInput('dashboard-consolidation-kpi-template', visibleTemplates.map((template) => ({
      value: template.id,
      label: `${template.name} · ${indicatorStatusLabels[template.status] ?? template.status}`,
    })), state.indicatorTemplateId)
    templateSelect.addEventListener('change', () => setIndicatorTemplate(templateSelect.value))
    section.append(field('Plantilla KPI', templateSelect))

    const template = selectedIndicatorTemplate()
    if (!template) {
      workspace.append(section)
      return
    }
    const status = element('span', `dashboard-consolidation-kpi-status dashboard-consolidation-kpi-status--${template.status}`,
      indicatorStatusLabels[template.status] ?? template.status)
    section.append(status)
    if (template.description) section.append(element('p', 'dashboard-consolidation-kpi-description', template.description))
    if (template.formula) section.append(element('small', 'dashboard-intelligence-muted', `Definición del catálogo: ${template.formula}`))
    if (template.availability_reasons?.length) {
      const reasons = element('ul', 'dashboard-consolidation-kpi-reasons')
      for (const reason of template.availability_reasons) reasons.append(element('li', '', reason))
      section.append(reasons)
    }

    const candidates = template.candidates ?? []
    if (!candidates.length) {
      section.append(feedback('info', 'Este KPI no se puede ejecutar todavía. La evaluación indica qué datos o validaciones faltan.'))
      workspace.append(section)
      return
    }
    const candidate = selectedIndicatorCandidate(template)
    if (state.indicatorCandidateId !== candidate.candidate_id) state.indicatorCandidateId = candidate.candidate_id
    const candidateSelect = selectInput('dashboard-consolidation-kpi-source', candidates.map((item) => ({
      value: item.candidate_id,
      label: `${displaySourceName(item.source_name)} · ${item.measure.name}${item.measure.currency ? ` · ${item.measure.currency}` : ''}`,
    })), candidate.candidate_id)
    candidateSelect.addEventListener('change', () => {
      state.indicatorCandidateId = candidateSelect.value
      const selected = candidates.find((item) => item.candidate_id === candidateSelect.value)
      state.indicatorDimensionId = selected?.default_dimension_id ?? ''
      render()
    })
    section.append(field(candidates.length > 1 ? 'Fuente y medida elegible' : 'Fuente y medida', candidateSelect))

    const dimensions = candidate.eligible_dimensions ?? []
    const requiredSellerDimension = Boolean(candidate.default_dimension_id && template.category === 'Vendedores')
    const dimensionOptions = [
      ...(!requiredSellerDimension ? [{ value: '', label: 'Total general · sin agrupación' }] : []),
      ...dimensions.map((dimension) => ({
        value: dimension.dimension_id,
        label: `${dimension.name} · ${displaySourceName(dimension.source_name)}${dimension.temporary ? ' · temporal' : ''}`,
      })),
    ]
    if (requiredSellerDimension && !dimensions.some((item) => item.dimension_id === state.indicatorDimensionId)) {
      state.indicatorDimensionId = candidate.default_dimension_id
    }
    const dimensionSelect = selectInput('dashboard-consolidation-kpi-dimension', dimensionOptions, state.indicatorDimensionId)
    dimensionSelect.addEventListener('change', () => { state.indicatorDimensionId = dimensionSelect.value })
    section.append(field('Agrupar resultado por', dimensionSelect))

    const grouped = Boolean(state.indicatorDimensionId)
    const availableVisualizations = visualizationOptions.filter(([value]) =>
      grouped ? value !== 'kpi' && value !== 'grouped_bar' : ['kpi', 'table'].includes(value))
    if (!availableVisualizations.some(([value]) => value === state.indicatorVisualization)) {
      state.indicatorVisualization = grouped ? 'bar_horizontal' : 'kpi'
    }
    const visualizationSelect = selectInput('dashboard-consolidation-kpi-visualization',
      availableVisualizations.map(([value, label]) => ({ value, label })), state.indicatorVisualization)
    visualizationSelect.addEventListener('change', () => { state.indicatorVisualization = visualizationSelect.value })
    section.append(field('Presentación', visualizationSelect))
    section.append(element('small', 'dashboard-intelligence-muted',
      `${candidate.relationships_validated.length + (dimensions.find((item) => item.dimension_id === state.indicatorDimensionId)?.relationships_used?.length ?? 0)} relaciones confirmadas revalidadas · resultado temporal, no certificado; puedes guardarlo como borrador.`))
    section.append(button(state.indicatorRunning ? 'Calculando…' : 'Ejecutar KPI', 'data-native-button',
      () => void runAvailableIndicator(candidate, state.indicatorDimensionId, state.indicatorVisualization),
      { disabled: state.indicatorRunning || state.running || state.loading
        || state.widgets.length + state.indicatorWidgets.length >= MAX_WIDGETS }))
    workspace.append(section)
  }

  function renderAutomaticReport(workspace) {
    const report = state.automaticReport
    const section = element('section', 'dashboard-consolidation-automatic')
    const heading = element('div', 'dashboard-intelligence-result-heading')
    heading.append(element('h2', '', 'Informe automático sugerido'))
    heading.append(button(state.automaticReportBusy ? 'Analizando…' : 'Actualizar informe',
      'data-native-button data-native-button--outline',
      () => void loadAutomaticReport(), { disabled: state.automaticReportBusy || state.loading || state.running }))
    section.append(heading)
    section.append(element('p', 'dashboard-intelligence-muted',
      'Borrador local · resultados no certificados · No se guarda ni publica en un Dashboard persistente.'))
    if (state.automaticReportBusy) {
      section.append(feedback('info', 'Buscando indicadores compatibles y preparando los resultados…'))
      workspace.append(section)
      return
    }
    if (state.automaticReportError) {
      section.append(feedback('warning', state.automaticReportError))
      workspace.append(section)
      return
    }
    if (!report) {
      section.append(feedback('info', 'El informe automático todavía no está disponible para esta revisión.'))
      workspace.append(section)
      return
    }
    const presentation = displayReport(report)
    const indicatorSummary = presentation.indicator_summary
    const reportMeta = `${presentation.widgets.length} visualizaciones · revisión ${presentation.revision} · ${presentation.rows_profiled.toLocaleString('es-DO')} filas perfiladas · resultados no certificados`
    const reportDetails = element('details', 'dashboard-consolidation-automatic-details dashboard-consolidation-automatic-report-details')
    reportDetails.append(element('summary', '', 'Detalles del informe'))
    reportDetails.append(element('p', 'dashboard-intelligence-muted',
      'AREX usa medidas detectadas y dimensiones de la misma fuente o de rutas confirmadas y revalidadas.'))
    reportDetails.append(element('small', 'dashboard-intelligence-muted', reportMeta))
    if (indicatorSummary) {
      const summary = element('div', 'dashboard-consolidation-automatic-summary')
      summary.append(
        element('span', '', `${indicatorSummary.calculated} KPI calculados`),
        element('span', '', `${indicatorSummary.template_count} plantillas en la biblioteca`),
        element('span', '', `${indicatorSummary.generated} plantillas compatibles compiladas para estos datos`),
        element('span', '', `${indicatorSummary.not_calculated} requieren datos o definiciones adicionales`),
      )
      reportDetails.append(summary)
    }
    if (presentation.patterns?.length) {
      const patterns = element('section', 'dashboard-consolidation-automatic-patterns')
      patterns.append(element('h3', '', 'Patrones cuantitativos observados'))
      const list = element('ul', '')
      for (const pattern of presentation.patterns) {
        list.append(element('li', '', `${pattern.source_name} · ${pattern.dimension_name}: ${pattern.category} presenta el mayor valor agregado observado de ${pattern.value}${pattern.unit ? ` ${pattern.unit}` : ''} en ${pattern.measure_name}.`))
      }
      patterns.append(list)
      reportDetails.append(patterns)
    }
    if (presentation.disclaimer) reportDetails.append(feedback('info', presentation.disclaimer))
    section.append(reportDetails)
    const kpiGrid = element('div', 'dashboard-consolidation-automatic-kpis')
    const chartGrid = element('div', 'dashboard-consolidation-automatic-charts')
    for (const widget of presentation.widgets) {
      const card = element('article', 'dashboard-consolidation-widget dashboard-consolidation-automatic-widget')
      const cardHeading = element('div', 'dashboard-intelligence-result-heading')
      const dimensionSource = widget.dimension_source_name && widget.dimension_source_id !== widget.source_id
        ? ` · dimensión desde ${widget.dimension_source_name}` : ''
      cardHeading.append(element('h3', '', widget.title),
        element('span', '', `${widget.source_name}${dimensionSource} · borrador`))
      card.append(cardHeading)
      card.append(renderDashboardAnalyticsResult(widget.result, presentation.catalog, widget.query))
      for (const warning of widget.warnings ?? []) card.append(feedback('info', warning))
      const targetGrid = widget.kind === 'kpi' ? kpiGrid : chartGrid
      targetGrid.append(card)
    }
    if (kpiGrid.childElementCount) section.append(kpiGrid)
    if (chartGrid.childElementCount) section.append(chartGrid)
    if (!presentation.widgets.length) {
      section.append(feedback('warning', 'No se encontró un indicador inequívoco para este proyecto. AREX no inventó una medida; revisa los requisitos pendientes.'))
    }
    if (presentation.quality_signals?.length) {
      const details = element('details', 'dashboard-consolidation-automatic-details')
      details.append(element('summary', '', `Señales de calidad (${presentation.quality_signals.length})`))
      const list = element('ul', '')
      for (const signal of presentation.quality_signals) {
        list.append(element('li', '', `${signal.source_name} · ${signal.column}: ${signal.count.toLocaleString('es-DO')} nulos (${signal.percentage}%).`))
      }
      details.append(list)
      section.append(details)
    }
    if (presentation.excluded?.length) {
      const details = element('details', 'dashboard-consolidation-automatic-details')
      details.append(element('summary', '', `Indicadores que requieren revisión (${presentation.excluded.length})`))
      const list = element('ul', '')
      for (const item of presentation.excluded) {
        const location = [item.source_name, item.column].filter(Boolean).join(' · ')
        list.append(element('li', '', `${location ? `${location}: ` : ''}${item.reason}`))
      }
      details.append(list)
      section.append(details)
    }
    workspace.append(section)
  }

  function render(container = host) {
    if (!container || disposed) return
    host = container
    container.replaceChildren()
    const workspace = element('section', 'dashboard-intelligence dashboard-consolidation')
    const heading = element('div', 'dashboard-intelligence-heading')
    heading.append(element('h2', '', 'Consolidación de Datos'), element('p', '',
      'Consulta medidas, dimensiones y consultas guardadas del proyecto con el motor analítico existente. Solo se ofrecen proyectos persistentes y accesibles para tu sesión y empresa.'))
    workspace.append(heading)
    renderProjectControls(workspace)
    if (state.loading) workspace.append(feedback('info', 'Cargando proyectos y catálogo semántico…'))
    if (state.error) workspace.append(feedback('error', state.error))
    if (state.notice) workspace.append(feedback('success', state.notice))
    if (state.project && state.catalog) {
      const metadata = element('div', 'dashboard-consolidation-project-meta')
      metadata.append(element('strong', '', `${state.project.name} · revisión ${state.catalogRevision}`),
        element('span', '', `${state.project.source_count} fuentes · ${state.project.total_rows.toLocaleString('es-DO')} filas · ${activeMeasures().length} medidas activas`))
      workspace.append(metadata)
      renderAutomaticReport(workspace)
      renderIndicatorSelector(workspace)
      renderIndicatorDrafts(workspace)
      renderBuilder(workspace)
      renderWidgets(workspace)
      renderAvailableIndicatorResults(workspace)
    } else if (!state.loading && !state.error && !state.projects.length) {
      workspace.append(feedback('info', state.notice || 'Guarda un proyecto de Consolidación antes de usarlo como origen.'))
    } else if (!state.loading && !state.error && !state.projectId) {
      workspace.append(feedback('info', 'Selecciona un proyecto persistente para consultar sus KPIs y dimensiones.'))
    }
    container.append(workspace)
  }

  window.addEventListener('arex:active-company-changed', onCompanyChanged)
  void loadProjects()
  return {
    render,
    dispose,
    isDisposed: () => disposed,
  }
}