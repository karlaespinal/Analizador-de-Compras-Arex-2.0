import { button, element, field, textInput } from '../core/dom.js'
import { streamEvents } from '../services/api-client.js'
import { getActiveCompanyId } from '../services/active-company.js'
import { getDatasetOwner } from '../services/active-dataset.js'
import { emit } from '../services/agent.js'

import { runPanel } from './consolidation-runs.js'
import { salesPrompt, salesOptions, salesFields, salesCard } from './consolidation-sales.js'

export const projectPrompts = ['Ventas netas por familia', 'Fuentes y columnas', 'Preparar modelo de ventas', salesPrompt]

function available(current) {
  return current.sources.filter(source => source.rows > 0 && source.columns?.length)
}

function reference(current) {
  const { project } = current
  if (!project || current.projectId !== project.project_id || current.companyId !== getActiveCompanyId()
      || current.scope !== JSON.stringify([getDatasetOwner(), getActiveCompanyId()])) return null
  const persistent = project.storage_mode === 'persistent'
  return {
    project_id: project.project_id, storage_mode: project.storage_mode,
    revision: Math.max(current.analyticsRevision, current.modelRevision, current.processingRevision,
      persistent ? project.version : 0),
    source_ids: available(current).map(source => source.source_id),
  }
}

export function projectView(current) {
  const ref = reference(current)
  const ui = current.assistantPreview
  const projectName = current.project?.name ?? ''
  if (!ref) return { projectName, projectSources: [], projectContextStatus: 'unavailable' }
  if (!ui || JSON.stringify(ref) !== ui.key) {
    return { projectName, projectRevision: ref.revision, projectSources: [], projectContextStatus: 'stale' }
  }
  const sources = available(current)
  const sourceById = new Map(sources.map(source => [source.source_id, source]))
  const requestedIds = Array.isArray(ui.ids) ? ui.ids : []
  const sourceIds = [...new Set(requestedIds)].filter(id => sourceById.has(id))
  const staleSelection = sourceIds.length !== requestedIds.length
  const projectSources = sourceIds.map(id => ({ source_id: id, logical_name: sourceById.get(id).logical_name }))
  return {
    projectName,
    projectRevision: ref.revision,
    projectSources,
    projectContextStatus: staleSelection ? 'stale' : sourceIds.length ? 'ready' : 'empty',
    project: { ...ref, source_ids: sourceIds },
    conversation_id: ui.conversationId,
  }
}

export function projectBody(project, message, voice = false, options = null, conversationId = null) {
  return { section: 'consolidacion-datos', data_enabled: true, project, message,
    ...(options ? { sales_options: options } : {}),
    ...(conversationId ? { conversation_id: conversationId } : {}),
    channel: voice ? 'voz' : 'texto', company_id: getActiveCompanyId() }
}

export function syncPreview(current) {
  const ref = reference(current)
  const key = JSON.stringify(ref)
  if (current.assistantPreview?.key === key) return
  current.assistantPreview?.request?.abort()
  current.assistantPreview = { key, ids: ref?.source_ids ?? [], conversationId: crypto.randomUUID(),
    open: false, goal: projectPrompts[0] }
  emit('project-context')
}

export function previewToggle(current, repaint) {
  const ui = current.assistantPreview
  const toggle = button('Analizar con AREX', 'data-native-button', () => {
    ui.open = !ui.open
    repaint()
    current.container?.querySelector(ui.open ? '[name="project-goal"]' : '[aria-controls="project-preview"]')?.focus()
  }, { disabled: Boolean(current.busy) || !available(current).length || !current.project })
  toggle.setAttribute('aria-controls', 'project-preview')
  toggle.setAttribute('aria-expanded', String(ui.open))
  if (toggle.disabled) toggle.title = 'Selecciona un proyecto y carga fuentes con datos.'
  return toggle
}

function modelPlan(data) {
  const plan = data.draft
  const section = element('section', 'arex-draft')
  const names = new Map(data.sources.map(s => [s.source_id, s.logical_name]))
  const fact = plan.tables[0]
  section.append(element('strong', '', 'Modelo estrella · ' + fact.name + ' · ' + fact.rows + ' filas'),
    element('div', '', 'Una fila por ' + plan.line + ' · ' + plan.quality_rules.length + ' controles superados'))
  for (const [currency, amount] of Object.entries(plan.totals)) {
    section.append(element('strong', '', 'Total conservado · ' + amount + ' ' + currency))
  }
  for (const link of plan.relationships) {
    const item = element('div', 'arex-draft-link')
    item.append(element('strong', '', link.target_table + ' → ' + fact.name + ' · Filtro 1:N'),
      element('div', '', 'PK (' + link.target_columns.join(', ') + ') → FK (' + link.source_columns.join(', ') + ')'),
      element('small', '', link.matched_records + ' filas coincidentes · ' + link.source_duplicates + ' repeticiones válidas en ventas'))
    section.append(item)
  }
  for (const table of plan.tables) {
    for (const [col, count] of Object.entries(table.trimmed)) {
      section.append(element('div', '', 'Quitar espacios exteriores · ' + table.name + ' · ' + col + ' · ' + count + ' filas'))
    }
  }
  for (const item of plan.omitted) {
    section.append(element('small', '', 'Sin copiar · ' + names.get(item.source_id) + ' · ' + item.reason))
  }
  const checks = element('details')
  checks.append(element('summary', '', 'Ver reglas y procedencia'))
  for (const rule of plan.quality_rules) {
    checks.append(element('div', '', names.get(rule.source_id) + ' · ' + rule.name + ' (' + rule.columns.join(', ') + ')'))
  }
  checks.append(element('small', '', 'Plan ' + plan.version + ' · ' + plan.plan_id))
  const download = button('Descargar plan JSON', 'data-native-button data-native-button--outline', () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(plan, null, 2)], { type: 'application/json' }))
    const anchor = element('a')
    anchor.href = url
    anchor.download = 'AREX-plan-' + plan.plan_id.slice(0, 12) + '.json'
    anchor.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  })
  const approve = button('Aprobar y abrir copia editable', 'data-native-button', () => {
    emit('project-copy', { project: data.context, plan_id: plan.plan_id })
  })
  section.append(checks, element('p', '', 'Al aprobar se crea un proyecto temporal con estas tablas y relaciones activas. Los datos y el modelo de origen se conservan. Guarda la copia si quieres conservarla tras reiniciar.'),
    element('small', '', 'El plan descargable contiene nombres, reglas y totales. Guárdalo de forma privada.'),
    download, approve)
  return section
}

function inspectionCard(inspection) {
  const section = element('section', 'arex-source-inspection')
  section.append(element('strong', '', `Inspección local · ${inspection.source_count} fuentes`))
  for (const source of inspection.sources ?? []) {
    const details = element('details')
    details.open = true
    details.append(element('summary', '', `${source.name} · ${source.rows} registros · ${source.column_count} columnas`))
    const table = document.createElement('table')
    const header = table.createTHead().insertRow()
    for (const title of ['Columna', 'Tipo', 'Concepto candidato', 'Nulos', 'Valores distintos', 'Cardinalidad']) {
      header.append(element('th', '', title))
    }
    const body = table.createTBody()
    for (const column of source.columns ?? []) {
      body.insertRow().append(
        element('td', '', column.name),
        element('td', '', column.suggested_type || column.data_type),
        element('td', '', column.semantic_type || 'sin sugerencia'),
        element('td', '', `${column.null_count} (${column.null_percentage} %)`),
        element('td', '', String(column.unique_values)),
        element('td', '', column.cardinality),
      )
    }
    const tableWrap = element('div', 'arex-source-table')
    tableWrap.append(table)
    details.append(tableWrap, element('small', '', `Filas duplicadas exactas · ${source.duplicate_rows}`))
    section.append(details)
  }
  const hypotheses = inspection.semantic_hypotheses ?? []
  if (hypotheses.length) {
    const details = element('details')
    details.append(element('summary', '', 'Candidatos semánticos · no aprobados'))
    for (const source of hypotheses) {
      for (const candidate of source.candidates ?? []) {
        details.append(element('div', '', `${source.source_name} · ${candidate.column} · ${(candidate.concept_candidates ?? []).join(' / ')} · ${candidate.status ?? 'candidato'} · confianza ${candidate.confidence}`),
          element('small', '', `Evidencia · ${(candidate.evidence ?? []).join(' · ')}`))
      }
    }
    section.append(details)
  }
  const relations = inspection.relationships ?? {}
  if (inspection.kind === 'relationships') {
    const details = element('details')
    details.append(element('summary', '', 'Relaciones candidatas · ninguna se crea automáticamente'))
    for (const relation of relations.candidates ?? []) {
      details.append(element('div', '', `${relation.source_table} (${(relation.source_columns ?? []).join(', ')}) → ${relation.target_table} (${(relation.target_columns ?? []).join(', ')}) · ${relation.cardinality} · ${relation.confidence_band ?? relation.confidence} · ${relation.status ?? 'candidata'}`),
        element('small', '', (relation.warnings ?? []).join(' · ') || 'Validación pendiente; revisar integridad y riesgo de multiplicación.'))
    }
    if (relations.status === 'no_candidates') details.append(element('p', '', 'No hay claves candidatas con evidencia suficiente.'))
    if (relations.status === 'limit_exceeded') details.append(element('p', '', 'El detector alcanzó sus límites seguros; reduce fuentes o columnas llave.'))
    section.append(details)
  }
  const quality = inspection.quality
  if (quality) {
    section.append(element('small', '', `Calidad · ${quality.missing_values} valores ausentes en ${quality.columns_with_missing_values} columnas · filas duplicadas exactas: ${Object.values(quality.duplicate_rows_by_source ?? {}).reduce((sum, count) => sum + count, 0)}`))
  }
  for (const limitation of inspection.limitations ?? []) section.append(element('small', 'arex-query-warning', limitation))
  return section
}

export function previewCard(data, actions = {}) {
  const card = element('section', 'arex-project-evidence')
  card.append(element('strong', '', 'Vista privada · Revisión ' + data.context.revision))
  if (data.plan.length) {
    const steps = element('ol')
    for (const item of data.plan) steps.append(element('li', '', item))
    card.append(steps)
  }
  if (data.draft) card.append(modelPlan(data))
  if (data.analysis) card.append(salesCard(data))
  if (data.semantic_query) card.append(semanticQueryCard(data.semantic_query, actions.onApproveMeasures))
  if (data.inspection) card.append(inspectionCard(data.inspection))
  const e = data.evidence
  if (e) {
    const names = Object.fromEntries(data.sources.map(s => [s.source_id, s.logical_name]))
    card.append(element('div', '', names[e.fact_id] + ' · ' + e.fact_key + ' → ' + names[e.dimension_id] + ' · ' + e.dimension_key),
      element('div', '', 'N:1 · Filtro de artículos a ventas · ' + e.matched_rows + ' de ' + e.rows + ' filas coincidentes'),
      element('div', '', e.unique_keys + ' claves distintas · ' + e.repetitions + ' repeticiones válidas en ventas'))
    const table = element('table')
    table.append(element('caption', '', 'Suma de ' + e.amount + ' por ' + e.family))
    const header = table.createTHead().insertRow()
    header.append(element('th', '', 'Familia'), element('th', '', e.currency))
    const body = table.createTBody()
    const format = value => new Intl.NumberFormat('es-BO', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value)
    for (const [name, value] of Object.entries(e.by_family)) {
      body.insertRow().append(element('td', '', name), element('td', '', format(value)))
    }
    table.createTFoot().insertRow().append(element('th', '', 'Total conciliado'), element('th', '', format(e.total)))
    card.append(table, element('small', '', 'Origen · ' + format(e.source_total) + ' ' + e.currency + ' · Todas las fechas'))
  }
  const info = element('details')
  info.open = data.intent === 'sources'
  info.append(element('summary', '', 'Fuentes y columnas seleccionadas'))
  for (const s of data.sources) {
    info.append(element('strong', '', s.logical_name + ' · ' + s.rows + ' filas'), element('div', '', s.columns.join(' · ')))
  }
  card.append(info)
  const trace = data.diagnostic_trace
  if (trace && typeof trace.request_id === 'string' && Array.isArray(trace.events)) {
    const diagnostics = element('details', 'arex-request-trace')
    const summary = element('summary', '', 'Trazabilidad técnica temporal · solo metadatos')
    const reference = element('p', '', 'ID de solicitud · ' + trace.request_id)
    const output = element('pre', '', JSON.stringify(trace, null, 2))
    diagnostics.append(summary, reference, output)
    card.append(diagnostics)
    if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
      window.requestAnimationFrame(() => {
        if (!diagnostics.isConnected || trace.events.some(item => item.stage === 'frontend.rendered')) return
        trace.events.push({ stage: 'frontend.rendered', outcome: 'completed', surface: 'project_preview' })
        output.textContent = JSON.stringify(trace, null, 2)
      })
    }
  }
  return card
}

function semanticQueryCard(query, onApproveMeasures) {
  const section = element('section', 'arex-semantic-query')
  const heading = query.reconciliation === 'reconciled'
    ? 'Consulta calculada y conciliada independientemente · medida temporal no certificada'
    : query.reconciliation === 'partially_reconciled'
      ? 'Consulta calculada · conciliación parcial'
    : query.validation === 'calculated_with_unverified_units'
    ? 'Consulta calculada · unidades o monedas sin verificar'
    : query.validation === 'calculated_with_temporary_measures'
      ? 'Consulta calculada con medidas temporales · no certificada independientemente'
    : query.status === 'ready' ? 'Consulta semántica verificada' : 'Consulta no ejecutada'
  section.append(element('strong', '', heading))
  if (query.status !== 'ready') {
    section.append(element('p', '', query.question || 'AREX necesita más información para proponer una consulta segura.'))
    if (query.diagnostic_id) section.append(element('small', '', 'Referencia de diagnóstico · ' + query.diagnostic_id))
    return section
  }
  section.append(element('div', '', 'Medidas · ' + (query.measures ?? []).join(' · ')),
    element('div', '', 'Dimensiones · ' + ((query.dimensions ?? []).join(' · ') || 'Totales')),
    element('div', '', 'Fuentes · ' + (query.sources ?? []).map(source => source.name).join(' · ')),
    element('small', '', 'Proveedor · ' + query.provider + ' · Modelo · ' + query.model))
  const temporaryDimensions = (query.temporary_dimensions ?? []).filter(dimension => dimension?.temporary !== false)
  if (temporaryDimensions.length) {
    const details = element('details', 'arex-temporary-dimensions')
    details.append(element('summary', '', `Dimensiones temporales · ${temporaryDimensions.length} · no guardadas`),
      element('small', '', 'Descubiertas localmente para esta revisión. La evidencia muestra perfiles agregados, no valores de filas.'))
    const sourceNames = new Map((query.sources ?? []).map(source => [source.source_id, source.name]))
    for (const dimension of temporaryDimensions) {
      details.append(element('div', '', `${dimension.name} · ${sourceNames.get(dimension.source_id) ?? 'Fuente seleccionada'} · ${dimension.column} · ${dimension.data_type} · ${dimension.validation_status}`),
        element('small', '', `Revisión ${dimension.project_revision} · ${dimension.profile_evidence?.rows ?? 0} filas · ${dimension.profile_evidence?.distinct ?? 0} valores distintos · ${Math.round((dimension.profile_evidence?.missing_ratio ?? 0) * 100)} % ausentes · requiere revalidación si cambia la fuente o el modelo`))
      for (const restriction of dimension.restrictions ?? []) {
        details.append(element('small', '', restriction))
      }
    }
    section.append(details)
  }
  for (const measure of query.proposed_measures ?? []) {
    const definition = element('details', 'arex-temporary-measure')
    definition.append(element('summary', '', `${measure.name} · medida temporal, no guardada`),
      element('code', '', measure.expression),
      element('small', '', `Dependencias · ${(measure.dependencies ?? []).join(' · ') || 'columnas de fuente'} · Unidad · ${measure.unit ?? 'no definida'} · Moneda · ${measure.currency ?? 'no definida'}`))
    const certification = measure.certification ?? {}
    const lifecycle = measure.lifecycle ?? {}
    definition.append(element('small', '', `Validación de catálogo · ${lifecycle.catalog_validation ?? 'pendiente'} · Definición empresarial · ${lifecycle.business_definition ?? 'no aprobada'} · Ejecución · ${lifecycle.execution ?? 'pendiente'} · Conciliación · ${lifecycle.reconciliation ?? 'pendiente'} · Certificación · ${certification.certification_status ?? 'not_certified'} · Persistencia · ${lifecycle.persistence ?? 'temporal'}`))
    if (certification.calculation_status) {
      definition.append(element('small', '', `Estado del cálculo independiente · ${certification.calculation_status}`))
    }
    if (certification.checks?.length) {
      definition.append(element('small', '', `Comprobaciones · ${certification.checks.join(' · ')}`))
    }
    if (certification.reason) definition.append(element('small', 'arex-query-warning', certification.reason))
    for (const warning of measure.warnings ?? []) definition.append(element('small', 'arex-query-warning', warning))
    section.append(definition)
  }
  const discovery = query.semantic_discovery
  if (discovery?.profiles?.length) {
    const hypotheses = element('details', 'arex-semantic-discovery')
    hypotheses.append(element('summary', '', 'Hipótesis semánticas locales · requieren validación'))
    hypotheses.append(element('small', '', 'Se basan en encabezados, tipos y perfiles agregados; nunca confirman equivalencias ni relaciones automáticamente. No se muestran valores de filas.'))
    for (const profile of discovery.profiles) {
      for (const candidate of profile.candidates ?? []) {
        const status = candidate.status === 'ambiguous' ? 'ambiguo' : 'candidato'
        hypotheses.append(element('div', '', `${profile.source_ref} · ${candidate.column} · ${candidate.concept_candidates.join(' / ')} · ${candidate.role_candidate} · ${status} · confianza ${candidate.confidence}`),
          element('small', '', `Perfil: ${candidate.profile.non_null} no nulos, ${candidate.profile.distinct} distintos, ${Math.round(candidate.profile.missing_ratio * 100)} % ausentes · Evidencia: ${candidate.evidence.join(' · ')}`))
      }
    }
    section.append(hypotheses)
  }
  const temporaryMeasures = (query.proposed_measures ?? []).filter(measure => measure.temporary === true)
  if (temporaryMeasures.length && onApproveMeasures) {
    const approve = button('Revisar y aprobar definiciones para guardar', 'data-native-button', () => {
      const measures = []
      for (const measure of temporaryMeasures) {
        const businessDefinition = window.prompt(`Escribe la definición empresarial aprobada para «${measure.name}».`, measure.description ?? '')
        if (businessDefinition === null) return
        const unit = window.prompt(`Unidad de «${measure.name}» (déjala vacía si no aplica o no está definida).`, measure.unit ?? '')
        if (unit === null) return
        const currency = window.prompt(`Moneda de «${measure.name}» (déjala vacía si no aplica o no está definida).`, measure.currency ?? '')
        if (currency === null) return
        measures.push({
          temporary_measure_id: measure.measure_id,
          name: measure.name,
          description: measure.description ?? '',
          business_definition: businessDefinition.trim(),
          source_id: measure.source_id,
          expression: measure.persist_expression ?? measure.expression,
          unit: unit.trim(),
          currency: currency.trim(),
          aggregation_type: measure.aggregation_type,
        })
      }
      if (measures.some(measure => measure.business_definition.length < 5)) {
        window.alert('Cada medida necesita una definición empresarial de al menos cinco caracteres.')
        return
      }
      if (window.confirm(`¿Apruebas explícitamente las definiciones de ${measures.length} medida(s) para guardarlas en este proyecto? La aprobación no certifica ni concilia sus resultados.`)) {
        onApproveMeasures(measures)
      }
    })
    section.append(element('p', '', 'Guardar requiere aprobación explícita de la definición empresarial. Las medidas guardadas seguirán marcadas como no conciliadas y no certificadas.'), approve)
  }
  const result = query.result ?? {}
  const columns = result.columns ?? []
  const records = result.records ?? []
  const presentation = query.presentation ?? {}
  if (presentation.title) section.append(element('h3', 'arex-semantic-title', presentation.title))
  if (presentation.metrics?.length) {
    const metrics = element('div', 'consolidation-metrics arex-semantic-metrics')
    for (const metric of presentation.metrics) {
      const card = element('article', 'consolidation-metric')
      const exact = metric.value == null ? '—' : String(metric.value)
      const number = Number(metric.value)
      const compact = Number.isFinite(number)
        ? new Intl.NumberFormat('es', { notation: 'compact', maximumFractionDigits: 2 }).format(number)
        : exact
      let formatted = exact
      if (Number.isFinite(number)) {
        try {
          formatted = /^[A-Z]{3}$/.test(metric.currency ?? '')
            ? new Intl.NumberFormat('es-DO', { style: 'currency', currency: metric.currency,
              minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(number)
            : new Intl.NumberFormat('es', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(number)
        } catch { formatted = exact }
      }
      const exactDetails = element('details', 'arex-semantic-exact-value')
      exactDetails.append(element('summary', '', 'Ver valor exacto'), element('code', '', exact))
      card.append(element('span', '', metric.name), element('strong', '', formatted),
        element('small', '', [metric.unit, `Vista compacta · ${compact}`, metric.certification].filter(Boolean).join(' · ') || 'Unidad no definida'),
        exactDetails)
      metrics.append(card)
    }
    section.append(metrics)
  }
  for (const warning of presentation.warnings ?? []) section.append(element('p', 'arex-semantic-warning', warning))
  const charts = presentation.charts?.length ? presentation.charts : presentation.chart ? [presentation.chart] : []
  for (const chart of charts) {
    if (!chart?.points?.length) continue
    const figure = element('figure', 'arex-semantic-chart')
    const grouped = chart.type === 'grouped_bar'
    figure.append(element('figcaption', '', grouped
      ? `${chart.series.map(item => item.name).join(' y ')} por ${chart.dimension} · barras comparativas`
      : `${chart.measure} por ${chart.dimension} · ${chart.type === 'line' ? 'tendencia' : 'comparación'}`))
    if (grouped) {
      const palette = ['var(--accent)', 'var(--warning-strong, #a15c00)', 'var(--success-strong, #08745f)', 'var(--info-strong, #315ca8)']
      const legend = element('div', 'arex-semantic-chart-legend')
      chart.series.forEach((series, index) => {
        const item = element('span', 'arex-semantic-chart-legend-item', series.name)
        item.style.setProperty('--semantic-series-color', palette[index % palette.length])
        legend.append(item)
      })
      figure.append(legend)
      const rows = element('div', 'arex-semantic-chart-categories')
      const values = chart.points.flatMap(point => point.values.map(item => Number(item.value)))
      const max = Math.max(0, ...values.filter(Number.isFinite).map(value => Math.abs(value))) || 1
      for (const point of chart.points) {
        const category = element('div', 'arex-semantic-chart-category')
        category.append(element('strong', '', String(point.label ?? 'Sin etiqueta')))
        const seriesRows = element('div', 'arex-semantic-chart-series')
        point.values.forEach((item, index) => {
          const value = Number(item.value)
          const seriesRow = element('div', 'arex-semantic-chart-series-row')
          const bar = element('span', 'arex-semantic-chart-bar')
          bar.setAttribute('aria-hidden', 'true')
          const fill = element('span', 'arex-semantic-chart-fill')
          fill.style.width = `${Number.isFinite(value) ? Math.min(100, Math.abs(value) / max * 100) : 0}%`
          fill.style.backgroundColor = palette[index % palette.length]
          bar.append(fill)
          seriesRow.append(element('span', '', String(item.name)), bar,
            element('strong', '', item.value == null ? '—' : String(item.value)))
          seriesRows.append(seriesRow)
        })
        category.append(seriesRows)
        rows.append(category)
      }
      figure.append(rows)
    } else if (chart.type === 'line' || chart.type === 'area') {
      const values = chart.points.map(point => Number(point.value))
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
      svg.setAttribute('viewBox', `0 0 ${Math.max(240, chart.points.length * 38)} 160`)
      svg.setAttribute('role', 'img')
      svg.setAttribute('aria-label', `${chart.measure} por ${chart.dimension}`)
      const width = Math.max(240, chart.points.length * 38)
      const finiteValues = values.filter(Number.isFinite)
      const minValue = Math.min(0, ...finiteValues)
      const maxValue = Math.max(0, ...finiteValues)
      const spread = maxValue - minValue || 1
      const points = values.map((value, index) => `${24 + index * (width - 48) / Math.max(1, values.length - 1)},${136 - ((Number.isFinite(value) ? value : minValue) - minValue) / spread * 112}`).join(' ')
      const line = document.createElementNS('http://www.w3.org/2000/svg', 'polyline')
      line.setAttribute('points', points)
      line.setAttribute('fill', 'none')
      line.setAttribute('stroke', 'currentColor')
      line.setAttribute('stroke-width', '3')
      svg.append(line)
      figure.append(svg)
    } else {
      const rows = element('div', 'arex-semantic-chart-rows')
      const values = chart.points.map(point => Number(point.value))
      const max = Math.max(0, ...values.filter(Number.isFinite).map(value => Math.abs(value))) || 1
      chart.points.forEach((point, index) => {
        const row = element('div', 'arex-semantic-chart-row')
        const value = values[index]
        const bar = element('span', 'arex-semantic-chart-bar')
        bar.setAttribute('aria-hidden', 'true')
        const fill = element('span', 'arex-semantic-chart-fill')
        fill.style.width = `${Number.isFinite(value) ? Math.min(100, Math.abs(value) / max * 100) : 0}%`
        bar.append(fill)
        row.append(element('span', '', String(point.label ?? 'Sin etiqueta')), bar,
          element('strong', '', String(point.value ?? '—')))
        rows.append(row)
      })
      figure.append(rows)
    }
    const selection = chart.selection ?? {}
    figure.append(element('small', '', `Se muestran ${chart.shown_points} de ${chart.total_points} grupos en la página (offset ${selection.offset ?? 0}, límite ${selection.page_limit ?? 'no definido'}), en el orden de la consulta. La tabla conserva los valores exactos de la página.`))
    section.append(figure)
  }
  if (!records.length) {
    section.append(element('p', '', 'La consulta no devolvió filas para los filtros seleccionados.'))
    return section
  }
  const table = document.createElement('table')
  const header = table.createTHead().insertRow()
  for (const column of columns) header.append(element('th', '', String(column)))
  const body = table.createTBody()
  for (const record of records) {
    const row = body.insertRow()
    for (const column of columns) row.append(element('td', '', String(record[column] ?? '')))
  }
  section.append(table, element('small', '', `${records.length} filas mostradas · ${result.total_rows ?? records.length} filas agrupadas · revisión ${query.revision}`))
  return section
}

async function preview(current, ui, repaint) {
  const project = projectView(current).project
  if (!project?.source_ids.length || ui.request || !ui.goal.trim()) return
  const controller = new AbortController()
  ui.request = controller
  ui.result = ui.error = null
  repaint()
  try {
    let answer
    await streamEvents('/api/v1/arex/chat/stream', {
      token: current.accessToken, signal: controller.signal,
      body: projectBody(project, ui.goal.trim(), false, salesOptions(ui), ui.conversationId),
      onEvent: ({ data }) => { if (data.ui?.type === 'project_preview') answer = data.ui.data },
    })
    if (!answer) throw new Error('No se recibió una vista verificable.')
    if (!controller.signal.aborted && current.assistantPreview === ui && projectView(current).project) ui.result = answer
  } catch (error) {
    if (!controller.signal.aborted) ui.error = error.message
  } finally {
    if (ui.request === controller) ui.request = null
    if (current.assistantPreview === ui && current.container) repaint()
  }
}

export function previewPanel(current, repaint) {
  const ui = current.assistantPreview
  const form = element('form', 'data-native-card arex-project-preview')
  form.id = 'project-preview'
  form.append(element('span', 'consolidation-kicker', 'AREX IA · MODO ASISTIDO'),
    element('h2', '', 'Vista previa del proyecto'),
    element('p', '', 'Las herramientas locales funcionan sin proveedor. Las consultas semánticas abiertas utilizan la autorización persistente configurada en AREX IA; se envían únicamente la pregunta, metadatos del esquema y el contexto analítico estructurado. Nunca se envían filas, valores de celdas, claves ni audio mediante esta autorización.'))
  const goal = textInput({ name: 'project-goal', value: ui.goal, required: true, maxLength: 4000 })
  goal.disabled = Boolean(ui.request)
  const clear = () => {
    ui.error = ui.result = null
    form.querySelector('[role="status"]')?.replaceChildren()
  }
  const options = salesFields(ui, () => { clear(); syncOptions() })
  const runs = runPanel(current, ui, () => projectView(current).project, previewCard)
  function syncOptions() {
    runs.sync?.()
    options.hidden = ui.goal.trim().toLowerCase() !== salesPrompt.toLowerCase()
    options.disabled = options.hidden || Boolean(ui.request)
  }
  syncOptions()
  goal.addEventListener('input', () => {
    ui.goal = goal.value
    syncOptions()
    clear()
  })
  const suggestions = element('div', 'consolidation-actions')
  for (const prompt of projectPrompts) {
    suggestions.append(button(prompt, 'data-native-button data-native-button--outline', () => {
      goal.value = prompt
      goal.dispatchEvent(new Event('input'))
      goal.focus()
    }, { disabled: Boolean(ui.request) }))
  }
  form.append(field('Objetivo del análisis', goal), suggestions)
  const choices = element('fieldset')
  choices.className = 'arex-project-source-selection'
  choices.tabIndex = -1
  choices.append(element('legend', '', 'Fuentes para esta vista y el chat del proyecto'))
  for (const s of available(current)) {
    const input = element('input')
    input.type = 'checkbox'
    input.checked = ui.ids.includes(s.source_id)
    input.disabled = Boolean(ui.request)
    input.addEventListener('change', () => {
      ui.ids = input.checked ? [...ui.ids, s.source_id] : ui.ids.filter(id => id !== s.source_id)
      ui.result = ui.error = null
      emit('project-context')
      form.querySelector('[role="status"]').replaceChildren()
      submit.disabled = !ui.ids.length
      runs.sync?.()
    })
    const label = element('label')
    label.append(input, element('span', '', s.logical_name + ' · ' + s.rows + ' filas'))
    choices.append(label)
  }
  const submit = button('Ver plan y resultado', 'data-native-button', null,
    { type: 'submit', disabled: !ui.ids.length || Boolean(ui.request || current.busy) })
  const result = element('div')
  result.setAttribute('role', 'status')
  if (ui.request) result.append(element('p', '', 'Verificando las fuentes seleccionadas…'))
  if (ui.error) result.append(element('p', '', ui.error))
  if (ui.result) result.append(element('p', '', ui.result.summary), previewCard(ui.result, {
    onApproveMeasures: measures => {
      const project = projectView(current).project
      const query = ui.result?.semantic_query
      if (!project || !query) return
      emit('approve-semantic-measures', {
        project_id: project.project_id,
        expected_revision: query.revision,
        measures,
      })
    },
  }))
  form.append(choices, options, submit, result, runs)
  form.addEventListener('submit', event => {
    event.preventDefault()
    if (!submit.disabled) void preview(current, ui, repaint)
  })
  return form
}
