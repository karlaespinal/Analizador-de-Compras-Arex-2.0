import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { requestApi } from '../services/api-client.js'

const visualizations = [
  ['table', 'Tabla'], ['kpi', 'Tarjeta KPI'], ['bar_horizontal', 'Barras'], ['column', 'Columnas'],
  ['line', 'Línea'], ['area', 'Área'], ['grouped_bar', 'Barras agrupadas'], ['stacked_bar', 'Barras apiladas'],
  ['matrix', 'Matriz'],
]
const periods = [
  ['', 'Sin período'], ['mtd', 'Mes a la fecha'], ['qtd', 'Trimestre a la fecha'],
  ['fiscal_qtd', 'Trimestre fiscal a la fecha'], ['ytd', 'Año a la fecha'],
  ['fiscal_ytd', 'Año fiscal a la fecha'], ['previous_month', 'Mes anterior'],
  ['previous_quarter', 'Trimestre anterior'], ['same_period_last_year', 'Mismo período del año anterior'],
  ['last_n_months', 'Últimos 12 meses'],
]
const comparisons = [
  ['', 'Sin comparación'], ['previous_period', 'Período anterior'], ['previous_month', 'Mes anterior'],
  ['previous_quarter', 'Trimestre anterior'], ['same_period_last_year', 'Mismo período año anterior'],
]

function valueOf(item, ...keys) {
  for (const key of keys) if (item?.[key] !== undefined && item?.[key] !== null) return item[key]
  return ''
}

function dateLabel(value) {
  if (!value) return 'Sin fecha de publicación'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString('es-ES')
}

function savedDefinition(widgetState) {
  return {
    widgets: widgetState.widgets.map(({ widget_id, title, query }) => ({ widget_id, title, query })),
    shared_filters: widgetState.sharedFilters.map((filter) => ({ ...filter })),
    layout: widgetState.widgets.map((item, index) => ({
      widget_id: item.widget_id, x: (index % 2) * 6, y: Math.floor(index / 2) * 3, width: 6, height: 3,
    })),
  }
}

function createState() {
  return {
    models: [], versions: [], context: null, modelId: '', version: '', snapshotHash: '',
    companyName: '',
    saved: [], savedId: '', dashboardName: '', widgets: [], results: {}, detail: null,
    loading: false, running: false, saving: false, error: '', notice: '', generation: 0,
    measureIds: [], dimensionId: '', matrixDimensionId: '', filterDimensionId: '', filterValue: '',
    filterOperator: 'eq', sharedFilters: [], visualization: 'table',
    period: '', comparison: '', asOf: new Date().toISOString().slice(0, 10),
    comparisonMode: 'equivalent_to_date', timeDimensionId: '', sortDirection: 'none', widgetTitle: '',
    rollingOperation: '', rollingSize: 3, includeSubtotals: false, hierarchyId: '', drillContext: null,
    detailRequest: null,
  }
}

export function createDashboardIntelligence(token, initial = null) {
  const state = createState()
  let host = null
  let disposed = false

  const api = (path, options = {}) => requestApi(path, { ...options, token })

  let queryController = null

  function resetResults() {
    queryController?.abort()
    queryController = null
    state.running = false
    state.results = {}
    state.detail = null
    state.detailRequest = null
    state.notice = ''
  }

  function render(container = host) {
    if (!container || disposed) return
    host = container
    container.replaceChildren()
    const workspace = element('section', 'dashboard-intelligence')
    const heading = element('div', 'dashboard-intelligence-heading')
    heading.append(element('div', '', 'Modelos empresariales publicados'), element('p', '',
      'Selecciona una versión inmutable. El Dashboard ejecuta medidas y filtros mediante AREX Analytical Engine.'))
    workspace.append(heading)

    const controls = element('div', 'dashboard-intelligence-model-controls')
    const modelOptions = state.models.map((model) => ({
      value: model.model_id,
      label: `${model.name} · ${model.category} · v${model.current_version}`,
    }))
    const modelSelect = selectInput('published-model', modelOptions, state.modelId, { placeholder: 'Selecciona un modelo publicado' })
    modelSelect.setAttribute('aria-label', 'Modelo publicado')
    modelSelect.addEventListener('change', () => {
      state.modelId = modelSelect.value
      state.version = ''
      state.context = null
      state.versions = []
      state.saved = []
      state.savedId = ''
      state.widgets = []
      state.sharedFilters = []
      resetResults()
      void loadVersions()
    })
    const versionOptions = state.versions.map((item) => ({
      value: String(item.version),
      label: `Versión ${item.version} · ${dateLabel(item.published_at)}`,
    }))
    const versionSelect = selectInput('published-version', versionOptions, state.version, { placeholder: 'Selecciona una versión' })
    versionSelect.setAttribute('aria-label', 'Versión publicada')
    versionSelect.disabled = !state.versions.length || state.loading
    versionSelect.addEventListener('change', () => {
      state.version = versionSelect.value
      state.savedId = ''
      state.widgets = []
      state.sharedFilters = []
      resetResults()
      void loadContext()
    })
    controls.append(field('Modelo', modelSelect), field('Versión inmutable', versionSelect))
    const reload = button(state.loading ? 'Cargando…' : 'Actualizar catálogo', 'data-native-button data-native-button--outline',
      () => void loadModels(), { disabled: state.loading })
    controls.append(reload)
    workspace.append(controls)

    if (state.loading) workspace.append(feedback('info', 'Cargando catálogo y metadatos publicados…'))
    if (state.error) workspace.append(feedback('error', state.error))
    if (state.notice) workspace.append(feedback('success', state.notice))
    if (state.context) {
      renderPublication(workspace)
      renderBuilder(workspace)
      renderSaved(workspace)
      if (state.detail) renderDetail(workspace)
      else renderResults(workspace)
    } else if (!state.loading && !state.error) {
      workspace.append(feedback('info', 'Selecciona una versión publicada para consultar sus medidas, dimensiones y fuentes.'))
    }
    container.append(workspace)
  }

  function renderPublication(container) {
    const model = state.context.model ?? {}
    const publication = state.context.publication ?? {}
    const summary = element('section', 'dashboard-intelligence-publication')
    const metadata = element('div', 'dashboard-intelligence-publication-meta')
    metadata.append(
      element('strong', '', `${model.name ?? 'Modelo'} · v${model.version ?? state.version}`),
      element('span', '', `Empresa propietaria: ${state.context.company_id ? (state.companyName || state.context.company_id) : 'ámbito personal'}`),
      element('span', '', `Publicado: ${dateLabel(publication.published_at)}`),
      element('span', '', `Proyecto de origen: ${model.source_project_id ?? '—'} · revisión ${model.source_revision ?? '—'}`),
      element('span', '', `${state.context.sources?.length ?? 0} fuentes · ${state.context.dimensions?.length ?? 0} dimensiones · ${state.context.measures?.length ?? 0} medidas`),
      element('span', '', `SHA-256: ${(model.snapshot_sha256 ?? '').slice(0, 16)}…`),
    )
    summary.append(metadata)
    if (publication.is_latest === false) {
      summary.append(feedback('warning', `Existe una versión posterior (v${publication.current_version}). Este análisis permanece en la versión ${model.version}; cambia explícitamente si deseas actualizarlo.`))
    }
    const warnings = publication.validation?.warnings ?? []
    const errors = publication.validation?.blockers ?? publication.validation?.errors ?? []
    if (errors.length || warnings.length) {
      const list = element('ul', 'dashboard-intelligence-findings')
      for (const item of [...errors, ...warnings].slice(0, 8)) {
        list.append(element('li', errors.includes(item) ? 'dashboard-intelligence-error' : '',
          typeof item === 'string' ? item : item.message ?? item.detail ?? JSON.stringify(item)))
      }
      summary.append(list)
    } else summary.append(feedback('success', 'La versión se publicó después de superar la validación del registro.'))
    const sources = state.context.sources ?? []
    if (sources.length) summary.append(dataTable(
      ['Fuente', 'Tipo', 'Registros', 'Columnas', 'Formato', 'SHA-256'],
      sources.map((source) => ({
        Fuente: source.logical_name ?? source.source_id,
        Tipo: source.source_kind ?? '—',
        Registros: source.rows ?? '—',
        Columnas: Array.isArray(source.columns) ? source.columns.length : '—',
        Formato: source.artifact_format ?? '—',
        'SHA-256': source.artifact_sha256 ?? '—',
      })),
      { wrapperClassName: 'native-table-wrap dashboard-intelligence-sources' },
    ))
    container.append(summary)
  }

  function renderBuilder(container) {
    const measures = state.context.measures ?? []
    const dimensions = state.context.dimensions ?? []
    const activeMeasures = measures.filter((measure) => measure.active !== false)
    const measureOptions = activeMeasures.map((measure) => ({
      value: valueOf(measure, 'measure_id', 'id'), label: `${measure.name}${measure.unit ? ` · ${measure.unit}` : ''}`,
    }))
    const dimensionOptions = [{ value: '', label: 'Sin agrupación' }, ...dimensions.map((dimension) => ({
      value: valueOf(dimension, 'dimension_id', 'id'), label: dimension.name ?? dimension.dimension_id,
    }))]
    const timeDimensions = dimensions.filter((dimension) => /date|time|fecha/i.test(`${dimension.data_type ?? ''} ${dimension.name ?? ''}`))
    const catalogCalendar = state.context.calendar
    if (catalogCalendar) {
      const calendarDimension = dimensions.find((dimension) =>
        dimension.source_id === catalogCalendar.source_id && dimension.column === catalogCalendar.column)
      if (calendarDimension && !timeDimensions.includes(calendarDimension)) timeDimensions.push(calendarDimension)
    }

    const builder = element('section', 'dashboard-intelligence-builder')
    builder.append(element('h2', '', 'Constructor analítico'))
    if (!measureOptions.length) {
      builder.append(feedback('warning', 'El modelo no publica medidas utilizables. No se generarán indicadores sustitutos ni valores cero.'))
      container.append(builder)
      return
    }
    const controls = element('div', 'dashboard-intelligence-builder-controls')
    if (!state.measureIds.length || state.measureIds.some((id) => !measureOptions.some((item) => item.value === id))) {
      state.measureIds = measureOptions.length ? [measureOptions[0].value] : []
    }
    const measure = selectInput('measure', measureOptions, state.measureIds[0] ?? '')
    measure.multiple = true
    measure.size = Math.min(5, Math.max(2, measureOptions.length))
    for (const option of measure.options) option.selected = state.measureIds.includes(option.value)
    measure.addEventListener('change', () => {
      const selected = Array.from(measure.selectedOptions, (option) => option.value)
      if (selected.length) state.measureIds = selected
    })
    const dimension = selectInput('dimension', dimensionOptions, state.dimensionId)
    dimension.addEventListener('change', () => { state.dimensionId = dimension.value })
    const matrixDimension = selectInput('matrix-dimension', dimensionOptions, state.matrixDimensionId)
    matrixDimension.addEventListener('change', () => { state.matrixDimensionId = matrixDimension.value })
    const hierarchies = state.context.hierarchies ?? []
    const hierarchy = selectInput('hierarchy', [{ value: '', label: 'Sin jerarquía' }, ...hierarchies.map((item) => ({
      value: item.hierarchy_id, label: item.name ?? item.hierarchy_id,
    }))], state.hierarchyId)
    hierarchy.addEventListener('change', () => {
      state.hierarchyId = hierarchy.value
      state.drillContext = null
    })
    const visualization = selectInput('visualization', visualizations.map(([value, label]) => ({ value, label })), state.visualization)
    visualization.addEventListener('change', () => { state.visualization = visualization.value })
    const filterDimension = selectInput('filter-dimension', dimensionOptions, state.filterDimensionId)
    filterDimension.addEventListener('change', () => { state.filterDimensionId = filterDimension.value })
    const filterValue = textInput({ name: 'filter-value', value: state.filterValue, placeholder: 'Valor exacto del filtro', maxLength: 120 })
    filterValue.addEventListener('input', () => { state.filterValue = filterValue.value })
    const sort = selectInput('sort-direction', [
      { value: 'none', label: 'Orden original del motor' },
      { value: 'desc', label: 'Medida descendente' },
      { value: 'asc', label: 'Medida ascendente' },
    ], state.sortDirection)
    sort.addEventListener('change', () => { state.sortDirection = sort.value })
    controls.append(
      field('Medidas semánticas (selección múltiple)', measure), field('Agrupar por dimensión', dimension),
      field('Visualización', visualization), field('Dimensión de filtro', filterDimension),
      field('Valor del filtro', filterValue), field('Columnas de matriz', matrixDimension),
      field('Orden', sort), field('Jerarquía', hierarchy),
    )
    const filterOperator = selectInput('filter-operator', [
      { value: 'eq', label: 'Igual a' }, { value: 'ne', label: 'Distinto de' },
      { value: 'gt', label: 'Mayor que' }, { value: 'gte', label: 'Mayor o igual' },
      { value: 'lt', label: 'Menor que' }, { value: 'lte', label: 'Menor o igual' },
      { value: 'contains', label: 'Contiene' }, { value: 'is_null', label: 'Es nulo' },
      { value: 'not_null', label: 'No es nulo' },
    ], state.filterOperator)
    filterOperator.addEventListener('change', () => { state.filterOperator = filterOperator.value })
    const filterActions = element('div', 'dashboard-intelligence-filter-controls')
    filterActions.append(field('Operador', filterOperator), button('Agregar filtro compartido', 'data-native-button data-native-button--outline', () => {
      const operator = state.filterOperator
      if (!state.filterDimensionId || (!['is_null', 'not_null'].includes(operator) && !state.filterValue.trim())) {
        state.error = 'Selecciona dimensión y valor antes de agregar un filtro.'
        render()
        return
      }
      const filter = {
        dimension_id: state.filterDimensionId, operator,
        value: ['is_null', 'not_null'].includes(operator) ? null : state.filterValue.trim(),
      }
      state.sharedFilters = state.sharedFilters.filter((item) => item.dimension_id !== filter.dimension_id)
      state.sharedFilters.push(filter)
      state.filterValue = ''
      state.error = ''
      applySharedFilters()
    }))
    builder.append(filterActions)
    if (state.sharedFilters.length) {
      const chips = element('div', 'dashboard-intelligence-filter-chips')
      for (const [index, filter] of state.sharedFilters.entries()) {
        const definition = dimensions.find((item) => valueOf(item, 'dimension_id', 'id') === filter.dimension_id)
        const label = `${definition?.name ?? filter.dimension_id} ${filter.operator} ${filter.value ?? ''}`.trim()
        chips.append(button(`${label} ×`, 'dashboard-intelligence-filter-chip', () => {
          state.sharedFilters.splice(index, 1)
          applySharedFilters()
        }))
      }
      builder.append(chips)
    }

    const temporal = element('div', 'dashboard-intelligence-temporal')
    if (timeDimensions.length) {
      const timeOptions = timeDimensions.map((item) => ({
        value: valueOf(item, 'dimension_id', 'id'), label: item.name ?? item.dimension_id,
      }))
      if (!timeOptions.some((item) => item.value === state.timeDimensionId)) state.timeDimensionId = timeOptions[0]?.value ?? ''
      const period = selectInput('period', [{ value: '', label: 'Sin período' }, ...periods.slice(1).map(([value, label]) => ({ value, label }))], state.period)
      period.addEventListener('change', () => { state.period = period.value })
      const cutOff = textInput({ name: 'as-of', value: state.asOf, type: 'date' })
      cutOff.addEventListener('change', () => { state.asOf = cutOff.value })
      const compare = selectInput('comparison', comparisons.map(([value, label]) => ({ value, label })), state.comparison)
      compare.addEventListener('change', () => { state.comparison = compare.value })
      const mode = selectInput('comparison-mode', [
        { value: 'equivalent_to_date', label: 'Período comparable a la fecha' },
        { value: 'full_period', label: 'Período completo' },
      ], state.comparisonMode)
      mode.addEventListener('change', () => { state.comparisonMode = mode.value })
      temporal.append(
        field('Fecha de corte', cutOff), field('Período', period), field('Comparar con', compare), field('Modo', mode),
      )
      const rolling = selectInput('rolling-operation', [
        { value: '', label: 'Sin ventana móvil' }, { value: 'rolling_sum', label: 'Suma móvil' },
        { value: 'rolling_average', label: 'Promedio móvil' }, { value: 'rolling_min', label: 'Mínimo móvil' },
        { value: 'rolling_max', label: 'Máximo móvil' }, { value: 'cumulative_sum', label: 'Acumulado' },
        { value: 'trailing_twelve_months', label: 'Trailing twelve months' },
      ], state.rollingOperation)
      rolling.addEventListener('change', () => { state.rollingOperation = rolling.value })
      const rollingSize = textInput({ name: 'rolling-size', value: state.rollingSize, type: 'number', min: 1, max: 120 })
      rollingSize.addEventListener('change', () => { state.rollingSize = Math.max(1, Math.min(120, Number(rollingSize.value) || 3)) })
      temporal.append(field('Ventana móvil', rolling), field('Tamaño en períodos', rollingSize))
      const timeDimension = selectInput('time-dimension', timeOptions, state.timeDimensionId)
      timeDimension.addEventListener('change', () => { state.timeDimensionId = timeDimension.value })
      temporal.append(field('Calendario', timeDimension))
    } else {
      temporal.append(feedback('info', 'No hay una dimensión de fecha publicada compatible; no se aplicarán comparaciones temporales.'))
    }
    builder.append(controls, temporal)
    const subtotalLabel = element('label', 'dashboard-intelligence-checkbox')
    const subtotalCheckbox = document.createElement('input')
    subtotalCheckbox.type = 'checkbox'
    subtotalCheckbox.checked = state.includeSubtotals
    subtotalCheckbox.addEventListener('change', () => { state.includeSubtotals = subtotalCheckbox.checked })
    subtotalLabel.append(subtotalCheckbox, element('span', '', 'Incluir subtotales recalculados por el motor'))
    builder.append(subtotalLabel)

    const title = textInput({ name: 'widget-title', value: state.widgetTitle ?? '', placeholder: 'Título de la visualización', maxLength: 120 })
    title.addEventListener('input', () => { state.widgetTitle = title.value })
    builder.append(field('Título', title))

    const actions = element('div', 'dashboard-intelligence-actions')
    actions.append(
      button('Agregar visualización', 'data-native-button data-native-button--outline', () => {
        if (state.widgets.length >= 12) {
          state.error = 'Un dashboard admite hasta 12 visualizaciones.'
          render()
          return
        }
        const query = buildQuery()
        if (!query) return
        const selectedMeasure = activeMeasures.find((item) => valueOf(item, 'measure_id', 'id') === state.measureIds[0])
        const widget = {
          widget_id: `widget-${Date.now()}-${state.widgets.length}`,
          title: (state.widgetTitle ?? '').trim() || selectedMeasure?.name || 'Análisis', query,
        }
        resetResults()
        state.widgets.push(widget)
        state.notice = `Visualización agregada; el dashboard contiene ${state.widgets.length} elemento(s).`
        render()
      }, { disabled: state.widgets.length >= 12 }),
      button(state.running ? 'Consultando…' : 'Ejecutar dashboard', 'data-native-button', () => void runDashboard(), { disabled: state.running }),
    )
    builder.append(actions)
    if (state.widgets.length) {
      builder.append(element('p', 'dashboard-intelligence-widget-count', `${state.widgets.length} visualización(es) configurada(s).`))
      const widgets = element('div', 'dashboard-intelligence-widget-list')
      for (const [index, widget] of state.widgets.entries()) {
        const row = element('div', 'dashboard-intelligence-widget-row')
        row.append(element('span', '', `${index + 1}. ${widget.title} · ${widget.query.visualization.type}`))
        row.append(button('Quitar', 'data-native-button data-native-button--outline', () => {
          state.widgets.splice(index, 1)
          resetResults()
          render()
        }))
        widgets.append(row)
      }
      builder.append(widgets)
    }
    container.append(builder)

    function buildQuery() {
      if (state.rollingOperation && state.period) {
        state.error = 'Elige una ventana móvil o un período comparativo; no se combinan ambos contextos en una consulta.'
        render()
        return null
      }
      if (state.visualization === 'matrix'
          && (!state.dimensionId || !state.matrixDimensionId || state.dimensionId === state.matrixDimensionId)) {
        state.error = 'La matriz requiere dimensiones diferentes para filas y columnas.'
        render()
        return null
      }
      if (state.visualization === 'matrix' && state.measureIds.length !== 1) {
        state.error = 'La matriz requiere exactamente una medida semántica.'
        render()
        return null
      }
      const activeHierarchy = hierarchies.find((item) => item.hierarchy_id === state.hierarchyId)
      const drillContext = state.drillContext ?? (activeHierarchy
        ? { hierarchy_id: activeHierarchy.hierarchy_id, level_index: 0, path: [] } : null)
      const hierarchyDimensionId = activeHierarchy?.levels?.[drillContext?.level_index]
      const dimensionIds = hierarchyDimensionId ? [hierarchyDimensionId] : (state.dimensionId ? [state.dimensionId] : [])
      if (state.visualization === 'matrix' && state.matrixDimensionId && !dimensionIds.includes(state.matrixDimensionId)) {
        dimensionIds.push(state.matrixDimensionId)
      }
      const query = {
        measure_ids: [...state.measureIds], dimension_ids: dimensionIds,
        filters: [], visualization: {
          type: state.visualization, dimension_id: dimensionIds[0] || null, measure_id: state.measureIds[0] ?? null,
        }, limit: 100, include_subtotals: state.includeSubtotals,
      }
      if (drillContext) query.drill_context = drillContext
      if (state.sortDirection !== 'none' && state.dimensionId) {
        const measureDefinitions = activeMeasures.filter((item) => state.measureIds.includes(valueOf(item, 'measure_id', 'id')))
        if (measureDefinitions.length) query.sort_by = [{ field: measureDefinitions[0].name, direction: state.sortDirection }]
      }
      if (state.visualization === 'matrix' && state.matrixDimensionId) {
        query.matrix = { column_dimension_id: state.matrixDimensionId, measure_id: state.measureIds[0] ?? null }
      }
      if (state.rollingOperation && timeDimensions.length && state.asOf) {
        query.rolling_window = {
          dimension_id: state.timeDimensionId || valueOf(timeDimensions[0], 'dimension_id', 'id'),
          operation: state.rollingOperation,
          unit: 'month', window_size: state.rollingOperation === 'trailing_twelve_months' ? 12 : state.rollingSize,
          as_of: state.asOf, include_current_period: true, allow_partial_history: true,
          missing_period_policy: 'ignore', null_policy: 'ignore',
        }
      } else if (state.period && timeDimensions.length && state.asOf) {
        query.time_context = {
          dimension_id: state.timeDimensionId || valueOf(timeDimensions[0], 'dimension_id', 'id'),
          operation: state.period, as_of: state.asOf, count: state.period === 'last_n_months' ? 12 : 1,
          comparison: state.comparison || null, comparison_mode: state.comparisonMode,
        }
      }
      return query
    }
  }

  function renderSaved(container) {
    const section = element('section', 'dashboard-intelligence-saved')
    section.append(element('h2', '', 'Dashboards guardados'))
    const controls = element('div', 'dashboard-intelligence-saved-controls')
    const options = state.saved.map((item) => ({
      value: item.dashboard_id, label: `${item.name} · v${item.model_version} · rev ${item.revision}`,
    }))
    const savedSelect = selectInput('saved-dashboard', options, state.savedId, { placeholder: 'Selecciona una configuración guardada' })
    savedSelect.addEventListener('change', () => void selectSaved(savedSelect.value))
    const name = textInput({ name: 'dashboard-name', value: state.dashboardName, placeholder: 'Nombre del dashboard', maxLength: 120 })
    name.addEventListener('input', () => { state.dashboardName = name.value })
    controls.append(field('Configuraciones de esta versión', savedSelect), field('Guardar como', name))
    const selectedSaved = state.saved.find((item) => item.dashboard_id === state.savedId)
    controls.append(button(state.saving ? 'Guardando…' : selectedSaved ? 'Guardar cambios' : 'Guardar dashboard', 'data-native-button', () => void saveDashboard(), {
      disabled: state.saving || state.running || !state.widgets.length,
    }))
    section.append(controls)
    if (state.saved.length) section.append(element('p', 'dashboard-intelligence-muted',
      'Las definiciones guardadas referencian una versión exacta; no almacenan copias de resultados ni de los datos.'))
    container.append(section)
  }

  function renderResults(container) {
    if (!Object.keys(state.results).length) return
    const section = element('section', 'dashboard-intelligence-results')
    section.append(element('h2', '', 'Resultados del modelo publicado'))
    for (const widget of state.widgets) {
      const response = state.results[widget.widget_id]
      if (!response) continue
      const result = response.result ?? {}
      const card = element('article', 'dashboard-intelligence-result-card')
      const head = element('div', 'dashboard-intelligence-result-heading')
      head.append(element('h3', '', widget.title), element('span', '', `Versión ${response.model?.version ?? state.version}`))
      card.append(head)
      const measureNames = widget.query.measure_ids.map((measureId) => valueOf((state.context.measures ?? []).find((item) =>
        valueOf(item, 'measure_id', 'id') === measureId), 'name')).filter(Boolean)
      if (widget.query.visualization.type === 'kpi') {
        const metrics = element('div', 'dashboard-intelligence-kpi-grid')
        for (const measureName of measureNames) {
          const value = result.totals?.[measureName]
          const comparable = result.comparison?.totals?.[measureName]
          const absolute = result.comparison?.absolute_change?.[measureName]
          const percent = result.comparison?.percent_change?.[measureName]
          const definition = (state.context.measures ?? []).find((item) => item.name === measureName)
          const metric = element('div', 'dashboard-intelligence-kpi-item')
          metric.append(
            element('span', '', `${measureName}${definition?.unit ? ` · ${definition.unit}` : ''}${definition?.currency ? ` · ${definition.currency}` : ''}`),
            element('strong', '', value === null || value === undefined ? 'No disponible' : String(value)),
          )
          if (result.comparison) {
            metric.append(element('small', 'dashboard-intelligence-kpi-comparison',
              `${result.comparison.period ?? 'Comparación'} · comparable ${comparable ?? 'No disponible'} · Δ ${absolute ?? 'No disponible'} · ${percent ?? 'No disponible'}%`))
          } else metric.append(element('small', 'dashboard-intelligence-kpi-comparison', 'Sin período comparable configurado'))
          if (result.comparison?.window?.end) metric.append(element('small', 'dashboard-intelligence-kpi-comparison', `Corte: ${result.comparison.window.end} · modo ${result.comparison.mode}`))
          metrics.append(metric)
        }
        card.append(metrics)
      } else if (['bar_horizontal', 'column', 'grouped_bar', 'stacked_bar', 'line', 'area'].includes(widget.query.visualization.type)) {
        renderChart(card, widget, result, measureNames)
      }
      const columns = result.columns ?? []
      const rows = result.records ?? []
      if (columns.length) {
        if (widget.query.visualization.type === 'matrix' && result.matrix) renderMatrix(card, result.matrix)
        else card.append(dataTable(columns, rows, {
          wrapperClassName: 'native-table-wrap dashboard-intelligence-result-table',
          onRowClick: rows.some((row) => row.dimension_keys && Object.keys(row.dimension_keys).length)
            ? (row) => void openDrillthrough(widget, row)
            : undefined,
        }))
        renderHierarchyActions(card, widget, rows)
      } else if (widget.query.visualization.type !== 'kpi') {
        card.append(feedback('info', 'El motor no devolvió filas para esta selección y contexto.'))
      }
      const provenance = element('p', 'dashboard-intelligence-muted',
        `Fuente de cálculo: AREX Analytical Engine · revisión del modelo ${state.context.model.source_revision} · snapshot ${state.snapshotHash.slice(0, 12)}…`)
      card.append(renderActiveContext(widget), provenance)
      section.append(card)
    }
    container.append(section)
  }

  function renderActiveContext(widget) {
    const active = element('div', 'dashboard-intelligence-active-context')
    const dimensionNames = new Map((state.context.dimensions ?? []).map((item) => [
      valueOf(item, 'dimension_id', 'id'), item.name ?? item.dimension_id,
    ]))
    const chips = []
    for (const filter of state.sharedFilters) {
      const value = Array.isArray(filter.value) ? filter.value.join(', ') : filter.value ?? 'Nulo'
      chips.push(`${dimensionNames.get(filter.dimension_id) ?? filter.dimension_id} ${filter.operator} ${value}`)
    }
    for (const filter of widget.query.filters ?? []) {
      const value = Array.isArray(filter.value) ? filter.value.join(', ') : filter.value ?? 'Nulo'
      chips.push(`${dimensionNames.get(filter.dimension_id) ?? filter.dimension_id} ${filter.operator} ${value}`)
    }
    if (widget.query.time_context) chips.push(`${widget.query.time_context.operation} · corte ${widget.query.time_context.as_of}`)
    if (widget.query.rolling_window) chips.push(`${widget.query.rolling_window.operation} · ${widget.query.rolling_window.window_size} ${widget.query.rolling_window.unit}(s)`)
    if (widget.query.drill_context) chips.push(`Nivel ${widget.query.drill_context.level_index + 1} de ${state.context.hierarchies?.find((item) => item.hierarchy_id === widget.query.drill_context.hierarchy_id)?.name ?? 'jerarquía'}`)
    if (!chips.length) return element('p', 'dashboard-intelligence-muted', 'Filtros activos: ninguno')
    for (const chip of chips) active.append(element('span', 'dashboard-intelligence-filter-chip', chip))
    return active
  }

  function renderMatrix(container, matrixData) {
    const dimensions = state.context.dimensions ?? []
    const columnDimension = dimensions.find((item) => valueOf(item, 'dimension_id', 'id') === matrixData.column_dimension_id)
    const rowDimensions = (matrixData.row_dimension_ids ?? []).map((id) => dimensions.find((item) => valueOf(item, 'dimension_id', 'id') === id)).filter(Boolean)
    const rowLabel = rowDimensions.map((item) => item.name).join(' · ') || 'Total'
    const columnLabels = (matrixData.columns ?? []).map((item) => `${columnDimension?.name ?? 'Dimensión'}: ${item.label ?? '(Nulo)'}`)
    const columns = [rowLabel, ...columnLabels, 'Total']
    const rows = (matrixData.rows ?? []).map((item) => {
      const row = { [rowLabel]: rowDimensions.map((dimension) => item.labels?.[valueOf(dimension, 'dimension_id', 'id')] ?? '(Nulo)').join(' · ') || 'Total' }
      matrixData.columns.forEach((column, index) => { row[columnLabels[index]] = item.cells?.[column.token] ?? null })
      row.Total = item.total
      return row
    })
    const total = { [rowLabel]: 'Total' }
    matrixData.columns.forEach((column, index) => { total[columnLabels[index]] = matrixData.column_totals?.[column.token] ?? null })
    total.Total = matrixData.grand_total
    rows.push(total)
    container.append(element('h4', '', 'Matriz · totales calculados por el motor'))
    container.append(dataTable(columns, rows, { wrapperClassName: 'native-table-wrap dashboard-intelligence-result-table' }))
    if (matrixData.truncated_columns) container.append(feedback('warning', `Se limitaron ${matrixData.truncated_columns} columnas de alta cardinalidad.`))
  }

  function renderHierarchyActions(container, widget, rows) {
    const drill = widget.query.drill_context
    const hierarchy = (state.context.hierarchies ?? []).find((item) => item.hierarchy_id === drill?.hierarchy_id)
    if (!hierarchy) return
    const currentDimensionId = hierarchy.levels?.[drill.level_index]
    const nextDimensionId = hierarchy.levels?.[drill.level_index + 1]
    if (!currentDimensionId) return
    const currentDimension = (state.context.dimensions ?? []).find((item) => valueOf(item, 'dimension_id', 'id') === currentDimensionId)
    const actions = element('div', 'dashboard-intelligence-drill-actions')
    if (drill.level_index > 0) {
      actions.append(button('Subir nivel', 'data-native-button data-native-button--outline', () => {
        const previousIndex = drill.level_index - 1
        const previousDimensionId = hierarchy.levels[previousIndex]
        widget.query = {
          ...widget.query, dimension_ids: [previousDimensionId],
          drill_context: { hierarchy_id: drill.hierarchy_id, level_index: previousIndex, path: drill.path.slice(0, previousIndex) },
          matrix: null, include_subtotals: false, visualization: { type: 'table' },
        }
        state.dimensionId = previousDimensionId
        state.drillContext = widget.query.drill_context
        state.visualization = 'table'
        void runDashboard()
      }))
    }
    if (nextDimensionId) {
      const nextDimension = (state.context.dimensions ?? []).find((item) => valueOf(item, 'dimension_id', 'id') === nextDimensionId)
      for (const row of rows.slice(0, 20)) {
        const stableValue = row.dimension_keys?.[currentDimensionId]
        if (stableValue === null || stableValue === undefined || row.row_type === 'grand_total' || row.row_type === 'subtotal') continue
        const label = row[currentDimension?.name] ?? stableValue
        actions.append(button(`Bajar a ${nextDimension?.name ?? 'siguiente nivel'} · ${label}`,
          'data-native-button data-native-button--outline', () => {
            const nextContext = { hierarchy_id: drill.hierarchy_id, level_index: drill.level_index + 1, path: [...drill.path, stableValue] }
            widget.query = {
              ...widget.query, dimension_ids: [nextDimensionId], drill_context: nextContext,
              matrix: null, include_subtotals: false, visualization: { type: 'table' },
            }
            state.dimensionId = nextDimensionId
            state.drillContext = nextContext
            state.visualization = 'table'
            void runDashboard()
          }))
      }
    }
    if (actions.childElementCount) container.append(actions)
  }

  function renderChart(container, widget, result, measureNames) {
    const rows = (result.records ?? []).slice(0, 12)
    const values = rows.flatMap((row) => measureNames.map((measure) => row[measure]))
      .filter((value) => value !== null && value !== undefined && Number.isFinite(Number(value))).map(Number)
    const max = Math.max(0, ...values)
    if (!rows.length || !values.length || max <= 0) {
      container.append(feedback('info', 'No hay valores numéricos disponibles para dibujar esta visualización.'))
      return
    }
    const chart = element('div', `dashboard-intelligence-chart dashboard-intelligence-chart--${widget.query.visualization.type}`)
    const dimensionId = widget.query.dimension_ids[0] ?? ''
    const dimension = (state.context.dimensions ?? []).find((entry) => valueOf(entry, 'dimension_id', 'id') === dimensionId)
    const labelFor = (row) => dimension ? row[dimension.name] ?? '—' : 'Total'
    if (widget.query.visualization.type === 'column') {
      chart.classList.add('dashboard-intelligence-chart--columns')
      const palette = ['#1e6f80', '#e7aa4a', '#b95d5d', '#6776a6', '#73a36e']
      for (const row of rows) {
        const group = element('div', 'dashboard-intelligence-column-group')
        const bars = element('div', 'dashboard-intelligence-column-bars')
        for (const [index, measureName] of measureNames.entries()) {
          const value = Number(row[measureName])
          if (row[measureName] === null || row[measureName] === undefined || !Number.isFinite(value)) continue
          const bar = element('span', 'dashboard-intelligence-column-bar')
          bar.style.height = `${Math.max(1, Math.min(100, Math.abs(value / max) * 100))}%`
          bar.style.backgroundColor = palette[index % palette.length]
          bar.title = `${measureName}: ${value}`
          bars.append(bar)
        }
        group.append(bars, element('span', 'dashboard-intelligence-chart-label', labelFor(row)))
        chart.append(group)
      }
      container.append(chart)
      return
    }
    if (['line', 'area'].includes(widget.query.visualization.type)) {
      const width = 720
      const height = 220
      const inset = 24
      const min = Math.min(0, ...values)
      const range = max - min || 1
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
      svg.setAttribute('viewBox', `0 0 ${width} ${height}`)
      svg.setAttribute('role', 'img')
      svg.setAttribute('aria-label', `${widget.title}: ${measureNames.join(', ')}`)
      const colors = ['#1e6f80', '#e7aa4a', '#b95d5d', '#6776a6', '#73a36e']
      for (const [seriesIndex, measureName] of measureNames.entries()) {
        const points = rows.map((row, index) => {
          const numeric = Number(row[measureName])
          if (row[measureName] === null || row[measureName] === undefined || !Number.isFinite(numeric)) return null
          return {
            x: inset + (rows.length === 1 ? 0 : index * (width - 2 * inset) / (rows.length - 1)),
            y: height - inset - ((numeric - min) / range) * (height - 2 * inset),
          }
        }).filter(Boolean)
        if (!points.length) continue
        const path = document.createElementNS('http://www.w3.org/2000/svg', 'path')
        path.setAttribute('d', points.map((point, index) => `${index ? 'L' : 'M'} ${point.x} ${point.y}`).join(' '))
        path.setAttribute('class', widget.query.visualization.type === 'area' ? 'dashboard-intelligence-area-path' : 'dashboard-intelligence-line-path')
        path.setAttribute('stroke', colors[seriesIndex % colors.length])
        if (widget.query.visualization.type === 'area') path.setAttribute('fill', colors[seriesIndex % colors.length])
        svg.append(path)
        points.forEach((point) => {
          const circle = document.createElementNS('http://www.w3.org/2000/svg', 'circle')
          circle.setAttribute('cx', point.x)
          circle.setAttribute('cy', point.y)
          circle.setAttribute('r', '3')
          circle.setAttribute('fill', colors[seriesIndex % colors.length])
          svg.append(circle)
        })
      }
      chart.append(svg)
      chart.append(element('p', 'dashboard-intelligence-chart-legend', measureNames.join(' · ')))
      chart.append(element('p', 'dashboard-intelligence-chart-legend', rows.map(labelFor).join(' · ')))
      container.append(chart)
      return
    }
    for (const row of rows) {
      const item = element('div', 'dashboard-intelligence-chart-row')
      item.append(element('span', 'dashboard-intelligence-chart-label', labelFor(row)))
      const series = element('span', 'dashboard-intelligence-chart-series')
      if (widget.query.visualization.type === 'stacked_bar') {
        const total = measureNames.reduce((sum, measureName) => {
          const value = Number(row[measureName])
          return Number.isFinite(value) && value > 0 ? sum + value : sum
        }, 0)
        if (total > 0) {
          const stacked = element('span', 'dashboard-intelligence-stacked-track')
          const palette = ['#1e6f80', '#e7aa4a', '#b95d5d', '#6776a6', '#73a36e']
          measureNames.forEach((measureName, index) => {
            const value = Number(row[measureName])
            if (!Number.isFinite(value) || value <= 0) return
            const segment = element('span', 'dashboard-intelligence-stacked-segment')
            segment.style.width = `${value / total * 100}%`
            segment.style.backgroundColor = palette[index % palette.length]
            segment.title = `${measureName}: ${value}`
            stacked.append(segment)
          })
          series.append(stacked, element('small', '', measureNames.join(' · ')),
            element('strong', '', total.toLocaleString('es-ES', { maximumFractionDigits: 2 })))
          item.append(series)
          chart.append(item)
          continue
        }
      }
      for (const [index, measureName] of measureNames.entries()) {
        const value = row[measureName]
        if (value === null || value === undefined || !Number.isFinite(Number(value))) continue
        const numeric = Number(value)
        const track = element('span', 'dashboard-intelligence-chart-track')
        const fill = element('span', 'dashboard-intelligence-chart-fill')
        fill.style.width = `${Math.max(1, Math.min(100, Math.abs(numeric / max) * 100))}%`
        fill.style.backgroundColor = ['#1e6f80', '#e7aa4a', '#b95d5d', '#6776a6', '#73a36e'][index % 5]
        track.append(fill)
        series.append(element('small', '', measureName), track,
          element('strong', '', numeric.toLocaleString('es-ES', { maximumFractionDigits: 2 })))
      }
      item.append(series)
      chart.append(item)
    }
    container.append(chart)
  }

  function renderDetail(container) {
    if (!state.detailRequest) {
      state.detail = null
      renderResults(container)
      return
    }
    const detail = state.detail
    const section = element('section', 'dashboard-intelligence-details')
    const components = detail?.detail?.components ?? []
    const maxRows = Math.max(0, ...components.map((component) => Number(component.total_rows) || 0))
    const offset = state.detailRequest?.offset ?? 0
    const limit = state.detailRequest?.limit ?? 50
    const sharedColumns = components.length
      ? components.map((component) => component.available_columns ?? []).reduce((shared, columns) => shared.filter((column) => columns.includes(column)))
      : []
    section.append(element('h2', '', 'Detalle autorizado'), element('p', 'dashboard-intelligence-muted',
      `Versión ${detail.version} · contexto revalidado · ${components.length} hecho(s) presentados por separado.`))
    section.append(button('Volver a resultados', 'data-native-button data-native-button--outline', () => {
      state.detail = null
      state.detailRequest = null
      render()
    }))
    if (sharedColumns.length) {
      const selectedColumns = selectInput('detail-columns', sharedColumns.map((column) => ({ value: column, label: column })),
        state.detailRequest.selectedColumns[0] ?? '')
      selectedColumns.multiple = true
      selectedColumns.size = Math.min(6, Math.max(2, sharedColumns.length))
      for (const option of selectedColumns.options) option.selected = state.detailRequest.selectedColumns.includes(option.value)
      selectedColumns.addEventListener('change', () => {
        const values = Array.from(selectedColumns.selectedOptions, (option) => option.value)
        if (values.length > 25) {
          state.error = 'El detalle admite como máximo 25 columnas.'
          render()
          return
        }
        state.detailRequest.selectedColumns = values
      })
      section.append(field('Columnas de detalle (selección opcional, máximo 25)', selectedColumns))
      section.append(button('Aplicar columnas', 'data-native-button data-native-button--outline', () => {
        state.detailRequest.offset = 0
        void loadDetailPage()
      }, { disabled: state.loading }))
    }
    const search = textInput({ name: 'detail-search', value: state.detailRequest.search, placeholder: 'Buscar en las columnas visibles', maxLength: 120 })
    search.addEventListener('input', () => { state.detailRequest.search = search.value })
    section.append(field('Búsqueda del detalle', search), button('Buscar', 'data-native-button data-native-button--outline', () => {
      state.detailRequest.offset = 0
      void loadDetailPage()
    }, { disabled: state.loading }))
    const result = detail.detail
    for (const component of components) {
      const card = element('article', 'dashboard-intelligence-detail-component')
      card.append(element('h3', '', `${component.source_name ?? component.source_id} · ${component.total_rows ?? 0} registros`))
      card.append(element('p', 'dashboard-intelligence-muted',
        (component.measure_definitions ?? []).map((measure) => `${measure.name}: ${measure.formula}`).join(' · ')))
      if (component.columns?.length) card.append(dataTable(component.columns, component.records ?? [], {
        wrapperClassName: 'native-table-wrap dashboard-intelligence-result-table',
      }))
      section.append(card)
    }
    if (!components.length) section.append(feedback('info', (result?.diagnostics ?? []).join(' ') || 'El motor no dispone de filas de detalle para esta medida.'))
    if (components.length && maxRows > limit) {
      const pagination = element('div', 'dashboard-intelligence-detail-pagination')
      pagination.append(
        button('Anterior', 'data-native-button data-native-button--outline', () => {
          state.detailRequest.offset = Math.max(0, offset - limit)
          void loadDetailPage()
        }, { disabled: offset <= 0 || state.loading }),
        element('span', '', `Filas ${offset + 1}–${Math.min(offset + limit, maxRows)} de hasta ${maxRows} por hecho`),
        button('Siguiente', 'data-native-button data-native-button--outline', () => {
          state.detailRequest.offset = offset + limit
          void loadDetailPage()
        }, { disabled: offset + limit >= maxRows || state.loading }),
      )
      section.append(pagination)
    }
    container.append(section)
  }

  async function loadModels() {
    resetResults()
    const generation = ++state.generation
    state.loading = true
    state.error = ''
    render()
    try {
      const payload = await api('/api/v1/dashboard/models?limit=100')
      if (disposed || generation !== state.generation) return
      state.models = payload.items ?? []
      if (initial) {
        if (!state.models.some(m => m.model_id === initial.model_id)) throw new Error('Modelo no disponible.')
        state.modelId = initial.model_id
        state.version = String(initial.version)
      }
      if (!state.modelId || !state.models.some((item) => item.model_id === state.modelId)) {
        state.modelId = state.models[0]?.model_id ?? ''
      }
      state.loading = false
      render()
      if (state.modelId) await loadVersions()
    } catch (error) {
      if (disposed || generation !== state.generation) return
      state.loading = false
      state.error = error instanceof Error ? error.message : 'No se pudo consultar el catálogo publicado.'
      render()
    }
  }

  async function loadVersions() {
    if (!state.modelId) return
    const generation = ++state.generation
    state.loading = true
    state.error = ''
    render()
    try {
      const versions = await api(`/api/v1/dashboard/models/${encodeURIComponent(state.modelId)}/versions`)
      if (disposed || generation !== state.generation) return
      state.versions = versions ?? []
      if (initial && !state.versions.some(v => v.version === initial.version && v.snapshot_sha256 === initial.snapshot_sha256)) {
        throw new Error('La publicación cambió. Revisa la selección.')
      }
      const selectedModel = state.models.find((item) => item.model_id === state.modelId)
      const latestVersion = String(selectedModel?.current_version ?? state.versions[0]?.version ?? '')
      if (!state.version || !state.versions.some((item) => String(item.version) === state.version)) state.version = latestVersion
      state.loading = false
      render()
      if (state.version) await loadContext()
    } catch (error) {
      if (disposed || generation !== state.generation) return
      state.loading = false
      state.error = error instanceof Error ? error.message : 'No se pudieron consultar las versiones.'
      render()
    }
  }

  async function loadContext() {
    if (!state.modelId || !state.version) return
    const generation = ++state.generation
    state.loading = true
    state.error = ''
    state.context = null
    state.snapshotHash = ''
    render()
    try {
      const context = await api(`/api/v1/dashboard/models/${encodeURIComponent(state.modelId)}/versions/${encodeURIComponent(state.version)}`)
      if (disposed || generation !== state.generation) return
      state.context = context
      state.snapshotHash = context.model?.snapshot_sha256 ?? ''
      state.companyName = ''
      if (context.company_id) {
        try {
          const companyContext = await api('/api/v1/companies/context')
          if (disposed || generation !== state.generation) return
          const company = (companyContext.companies ?? []).find((item) => item.id === context.company_id)
          state.companyName = company?.nombre_comercial || company?.nombre || ''
        } catch {
          state.companyName = ''
        }
      }
      const availableMeasures = (context.measures ?? []).filter((item) => item.active !== false)
        .map((item) => valueOf(item, 'measure_id', 'id'))
      state.measureIds = state.measureIds.filter((item) => availableMeasures.includes(item))
      if (!state.measureIds.length && availableMeasures.length) state.measureIds = [availableMeasures[0]]
      const availableDimensions = (context.dimensions ?? []).map((item) => valueOf(item, 'dimension_id', 'id'))
      if (!availableDimensions.includes(state.dimensionId)) state.dimensionId = ''
      if (!availableDimensions.includes(state.matrixDimensionId)) state.matrixDimensionId = ''
      if (!availableDimensions.includes(state.filterDimensionId)) state.filterDimensionId = ''
      state.timeDimensionId = availableDimensions.includes(state.timeDimensionId) ? state.timeDimensionId : ''
      state.loading = false
      render()
      await loadSaved()
    } catch (error) {
      if (disposed || generation !== state.generation) return
      state.loading = false
      state.context = null
      state.error = error instanceof Error ? error.message : 'No se pudo recuperar el contexto publicado.'
      render()
    }
  }

  async function loadSaved() {
    if (!state.modelId || !state.version) return
    const generation = state.generation
    try {
      const payload = await api(`/api/v1/dashboard/saved?model_id=${encodeURIComponent(state.modelId)}&limit=100`)
      if (disposed || generation !== state.generation) return
      state.saved = payload.items ?? []
      render()
    } catch (error) {
      if (!disposed && generation === state.generation) {
        state.error = error instanceof Error ? error.message : 'No se pudieron cargar los dashboards guardados.'
        render()
      }
    }
  }

  function currentQuery(template) {
    return JSON.parse(JSON.stringify(template))
  }

  function applySharedFilters() {
    const repeat = state.running || Object.keys(state.results).length > 0
    resetResults()
    if (repeat && !state.loading && !state.saving) void runDashboard()
    else render()
  }

  async function runDashboard() {
    if (!state.context || !state.widgets.length || state.running || state.loading || state.saving) return
    const generation = ++state.generation
    const controller = new AbortController()
    queryController = controller
    const valid = () => !disposed && !controller.signal.aborted && generation === state.generation
    state.running = true
    state.error = ''
    state.notice = ''
    state.results = {}
    state.detail = state.detailRequest = null
    render()
    const next = {}
    for (const widget of state.widgets) {
      try {
        const response = await api(
          `/api/v1/dashboard/models/${encodeURIComponent(state.modelId)}/versions/${encodeURIComponent(state.version)}/query`,
          { method: 'POST', signal: controller.signal,
            body: { expected_snapshot_sha256: state.snapshotHash, query: queryWithSharedFilters(widget.query) } },
        )
        if (!valid()) return
        if (response.model?.model_id !== state.modelId || String(response.model?.version) !== state.version ||
            response.model?.snapshot_sha256 !== state.snapshotHash) {
          throw new Error('La respuesta no corresponde a la publicación seleccionada.')
        }
        next[widget.widget_id] = response
      } catch (error) {
        if (!valid()) return
        state.error = widget.title + ' · ' + (error instanceof Error ? error.message : 'Falló la consulta.')
        break
      }
    }
    if (!valid()) return
    if (!state.error) state.results = next
    state.running = false
    queryController = null
    render()
  }

  async function saveDashboard() {
    const name = state.dashboardName.trim()
    if (!name || !state.widgets.length || state.saving) {
      state.error = 'Indica un nombre y agrega al menos una visualización antes de guardar.'
      render()
      return
    }
    const generation = state.generation
    state.saving = true
    state.error = ''
    render()
    try {
      const existing = state.saved.find((item) => item.dashboard_id === state.savedId)
      const editing = existing && existing.model_id === state.modelId && String(existing.model_version) === state.version
      const payload = await api(editing ? `/api/v1/dashboard/saved/${encodeURIComponent(existing.dashboard_id)}` : '/api/v1/dashboard/saved', {
        method: editing ? 'PUT' : 'POST', body: {
          model_id: state.modelId, version: Number(state.version), expected_snapshot_sha256: state.snapshotHash,
          name, definition: savedDefinition(state), ...(editing ? { expected_revision: existing.revision } : {}),
        },
      })
      if (disposed || generation !== state.generation) return
      state.notice = `Dashboard «${payload.name}» guardado en la versión ${payload.model_version}, revisión ${payload.revision}.`
      state.dashboardName = ''
      state.savedId = payload.dashboard_id
      state.saved = [payload, ...state.saved.filter((item) => item.dashboard_id !== payload.dashboard_id)]
    } catch (error) {
      if (disposed || generation !== state.generation) return
      state.error = error instanceof Error ? error.message : 'No se pudo guardar el dashboard.'
    } finally {
      if (!disposed && generation === state.generation) {
        state.saving = false
        render()
      }
    }
  }

  async function selectSaved(dashboardId, expected = null) {
    const generation = ++state.generation
    state.savedId = dashboardId
    state.loading = true
    state.error = ''
    resetResults()
    render()
    try {
      const saved = await api(`/api/v1/dashboard/saved/${encodeURIComponent(dashboardId)}`)
      if (disposed || generation !== state.generation) return
      if (expected && (saved.model_id !== expected.model_id || saved.model_version !== expected.version ||
          saved.snapshot_sha256 !== expected.snapshot_sha256 || saved.revision !== expected.revision)) {
        throw new Error('Cambió la revisión del dashboard. Solicita una nueva consulta.')
      }
      if (saved.model_id !== state.modelId) {
        state.modelId = saved.model_id
        state.version = String(saved.model_version)
        state.context = null
        state.sharedFilters = saved.definition?.shared_filters ?? []
        state.loading = false
        render()
        await loadVersions()
      } else if (String(saved.model_version) !== state.version) {
        state.version = String(saved.model_version)
        state.sharedFilters = saved.definition?.shared_filters ?? []
        state.loading = false
        render()
        await loadContext()
      }
      if (disposed || !state.context) return
      if (state.context.model?.snapshot_sha256 !== saved.snapshot_sha256) {
        throw new Error('La definición guardada no coincide con el snapshot publicado asociado.')
      }
      state.widgets = (saved.definition?.widgets ?? []).map((item) => ({
        widget_id: item.widget_id, title: item.title, query: item.query,
      }))
      state.sharedFilters = saved.definition?.shared_filters ?? []
      state.dashboardName = saved.name
      state.results = {}
      if (expected?.execute) {
        state.loading = false
        await runDashboard()
        return
      }
      state.notice = `Configuración cargada desde la revisión ${saved.revision}; ejecuta el dashboard para actualizar sus resultados.`
      state.loading = false
      render()
    } catch (error) {
      if (disposed) return
      state.loading = false
      state.error = error instanceof Error ? error.message : 'No se pudo recuperar la configuración guardada.'
      render()
    }
  }

  async function openDrillthrough(widget, row) {
    const measureId = widget.query.measure_ids?.[0]
    const dimensionKeys = row.dimension_keys
    if (!measureId || !dimensionKeys || !Object.keys(dimensionKeys).length) return
    state.detailRequest = {
      query: queryWithSharedFilters(widget.query), measureId, dimensionKeys, offset: 0, limit: 50,
      selectedColumns: [], search: '',
    }
    await loadDetailPage()
  }

  async function loadDetailPage() {
    if (!state.detailRequest) return
    const generation = ++state.generation
    state.loading = true
    state.error = ''
    render()
    try {
      const detail = await api(
        `/api/v1/dashboard/models/${encodeURIComponent(state.modelId)}/versions/${encodeURIComponent(state.version)}/drillthrough`,
        { method: 'POST', body: {
          expected_snapshot_sha256: state.snapshotHash,
          query: state.detailRequest.query, measure_id: state.detailRequest.measureId,
          dimension_keys: state.detailRequest.dimensionKeys, columns: state.detailRequest.selectedColumns,
          offset: state.detailRequest.offset, limit: state.detailRequest.limit, search: state.detailRequest.search,
        } },
      )
      if (disposed || generation !== state.generation) return
      state.detail = detail
      state.loading = false
      render()
    } catch (error) {
      if (disposed || generation !== state.generation) return
      state.loading = false
      state.error = error instanceof Error ? error.message : 'No se pudo consultar el detalle autorizado.'
      render()
    }
  }

  const handleCompanyChanged = () => {
    initial = null
    state.generation += 1
    state.models = []
    state.versions = []
    state.context = null
    state.modelId = ''
    state.version = ''
    state.snapshotHash = ''
    state.saved = []
    state.savedId = ''
    state.dashboardName = ''
    state.widgets = []
    state.sharedFilters = []
    state.measureIds = []
    state.dimensionId = ''
    state.matrixDimensionId = ''
    state.filterDimensionId = ''
    state.filterValue = ''
    state.period = ''
    state.comparison = ''
    state.timeDimensionId = ''
    state.rollingOperation = ''
    state.hierarchyId = ''
    state.drillContext = null
    state.loading = false
    state.error = ''
    resetResults()
    render()
    void loadModels()
  }

  function queryWithSharedFilters(template) {
    const query = currentQuery(template)
    const filters = [...(query.filters ?? [])]
    const seen = new Set(filters.map((item) => `${item.dimension_id}:${item.operator}:${JSON.stringify(item.value)}`))
    for (const filter of state.sharedFilters) {
      const key = `${filter.dimension_id}:${filter.operator}:${JSON.stringify(filter.value)}`
      if (!seen.has(key)) {
        filters.push({ ...filter })
        seen.add(key)
      }
    }
    query.filters = filters
    return query
  }

  window.addEventListener('arex:active-company-changed', handleCompanyChanged)

  void loadModels().then(() => {
    const expected = initial
    initial = null
    if (!disposed && expected && state.context?.model?.snapshot_sha256 === expected.snapshot_sha256) {
      void selectSaved(expected.dashboard_id, expected)
    }
  })

  return {
    render,
    isDisposed: () => disposed,
    dispose() {
      if (disposed) return
      disposed = true
      queryController?.abort()
      state.generation += 1
      window.removeEventListener('arex:active-company-changed', handleCompanyChanged)
      host?.replaceChildren()
    },
  }
}