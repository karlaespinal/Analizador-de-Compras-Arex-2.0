import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'

const SECTIONS = [
  ['summary', 'Resumen'], ['entities', 'Entidades'], ['normalization', 'Normalización'],
  ['matches', 'Coincidencias'], ['golden', 'Registros maestros'], ['relations', 'Alias y equivalencias'],
  ['rules', 'Reglas'], ['audit', 'Auditoría'],
]

const DOMAIN_TYPES = [
  ['products', 'Productos'], ['suppliers', 'Proveedores'], ['customers', 'Clientes'], ['brands', 'Marcas'],
  ['manufacturers', 'Fabricantes'], ['families', 'Familias'], ['categories', 'Categorías'],
  ['warehouses', 'Almacenes'], ['units', 'Unidades'], ['custom', 'Personalizado'],
]

const DEFAULT_ATTRIBUTES = [
  { attribute_id: 'reference', name: 'Referencia', data_type: 'reference', required: true, business_key: true, weight: 2,
    comparison: 'normalized', threshold: 1, blocking: true, blocking_strategies: ['exact', 'prefix', 'ngrams'], block_if_different: true,
    normalization: ['unicode_nfkc', 'strip', 'collapse_whitespace', 'casefold'], numeric_tolerance: 0, survivorship: 'source_priority' },
  { attribute_id: 'description', name: 'Descripción', data_type: 'text', required: true, business_key: false, weight: 1,
    comparison: 'text_similarity', threshold: 0.72, blocking: true, blocking_strategies: ['tokens', 'ngrams'], block_if_different: false,
    normalization: ['unicode_nfkc', 'strip', 'collapse_whitespace', 'casefold', 'accent_fold'], numeric_tolerance: 0, survivorship: 'most_complete' },
  { attribute_id: 'brand', name: 'Marca', data_type: 'text', required: false, business_key: false, weight: 1,
    comparison: 'normalized', threshold: 0.85, blocking: true, blocking_strategies: ['exact', 'tokens'], block_if_different: false,
    normalization: ['unicode_nfkc', 'strip', 'collapse_whitespace', 'casefold'], numeric_tolerance: 0, survivorship: 'source_priority' },
]

export function createMdmDraft(sources = []) {
  const first = sources[0]
  return {
    expected_revision: 0,
    name: 'Maestro de productos',
    domain_type: 'products',
    description: '',
    attributes: structuredClone(DEFAULT_ATTRIBUTES),
    source_mappings: first ? [defaultMapping(first, DEFAULT_ATTRIBUTES)] : [],
    match_threshold: 0.9,
    review_threshold: 0.55,
    max_candidates: 5000,
    max_block_size: 200,
    max_comparisons: 100000,
    max_candidates_per_record: 1000,
    max_memory_bytes: 536870912,
    max_runtime_seconds: 300,
  }
}

function normalizedName(value) {
  return String(value ?? '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]/g, '')
}

function defaultColumn(attribute, columns) {
  const wanted = normalizedName(`${attribute.attribute_id} ${attribute.name}`)
  return columns.find((column) => normalizedName(column) === normalizedName(attribute.attribute_id))
    ?? columns.find((column) => normalizedName(column) === normalizedName(attribute.name))
    ?? columns.find((column) => wanted.length > 4 && wanted.includes(normalizedName(column)))
    ?? ''
}

function defaultMapping(source, attributes) {
  const columns = source.columns ?? []
  const keyColumn = columns.find((column) => /(^id$|_id$|^id_|sku|c[oó]digo|clave|reference|referencia)/i.test(column)) ?? columns[0] ?? ''
  return {
    source_id: source.source_id,
    priority: 100,
    record_key_columns: keyColumn ? [keyColumn] : [],
    attributes: Object.fromEntries(attributes.map((attribute) => [attribute.attribute_id,
      attribute.business_key ? keyColumn : defaultColumn(attribute, columns),
    ]).filter(([, column]) => column)),
  }
}

function clone(value) {
  return JSON.parse(JSON.stringify(value))
}

function checkbox(label, checked, onChange, value = '') {
  const wrapper = element('label', 'mdm-check')
  const input = document.createElement('input')
  input.type = 'checkbox'
  input.checked = checked
  input.value = value
  input.addEventListener('change', () => onChange(input.checked))
  wrapper.append(input, element('span', '', label))
  return wrapper
}

function updateAttribute(draft, attributeId, key, value) {
  const next = clone(draft)
  next.attributes = next.attributes.map((item) => item.attribute_id === attributeId ? { ...item, [key]: value } : item)
  return next
}

function renderDomainEditor({ sources, domain, draft, busy, onDraftChange, onSaveDomain, onNewDomain }) {
  let draftState = clone(draft)
  const setDraft = (next, refresh = false) => {
    draftState = clone(next)
    onDraftChange(draftState, refresh)
  }
  const panel = element('section', 'consolidation-panel mdm-domain-editor')
  const selectedDomain = domain?.domain_id
  panel.append(element('h3', '', selectedDomain ? `Configuración · ${domain.name}` : 'Crear dominio de entidades'))
  if (!draft) {
    panel.append(feedback('info', 'Selecciona un dominio o inicia uno nuevo.'))
    panel.append(button('Nuevo dominio', 'data-native-button', onNewDomain))
    return panel
  }
  const name = textInput({ name: 'mdm-domain-name', value: draftState.name ?? '', required: true, maxLength: 120 })
  name.addEventListener('input', () => setDraft({ ...draftState, name: name.value }))
  const type = selectInput('mdm-domain-type', DOMAIN_TYPES.map(([value, label]) => ({ value, label })), draftState.domain_type)
  type.addEventListener('change', () => setDraft({ ...draftState, domain_type: type.value }))
  const description = textInput({ name: 'mdm-domain-description', value: draftState.description ?? '', maxLength: 500 })
  description.addEventListener('input', () => setDraft({ ...draftState, description: description.value }))
  panel.append(field('Nombre del dominio', name), field('Tipo', type), field('Descripción', description))

  const limits = element('div', 'mdm-execution-limits')
  for (const [key, label, min, max] of [
    ['max_block_size', 'Máximo de registros por bloque', 2, 2000],
    ['max_comparisons', 'Máximo de comparaciones', 1, 200000],
    ['max_candidates', 'Máximo de candidatos', 1, 10000],
    ['max_candidates_per_record', 'Máximo de candidatos por registro', 1, 10000],
    ['max_memory_mib', 'Memoria estimada máxima (MiB)', 32, 2048],
    ['max_runtime_seconds', 'Duración máxima (s)', 10, 3600],
  ]) {
    const defaults = { max_block_size: 200, max_comparisons: 100000, max_candidates: 5000,
      max_candidates_per_record: 1000, max_memory_mib: 512, max_runtime_seconds: 300 }
    const value = key === 'max_memory_mib'
      ? Math.round((draftState.max_memory_bytes ?? 536870912) / 1048576)
      : draftState[key] ?? defaults[key]
    const input = textInput({ name: `mdm-limit-${key}`, type: 'number', min, max, value })
    input.addEventListener('change', () => setDraft({
      ...draftState,
      [key === 'max_memory_mib' ? 'max_memory_bytes' : key]: key === 'max_memory_mib'
        ? Number(input.value) * 1048576 : Number(input.value),
    }))
    limits.append(field(label, input))
  }
  panel.append(limits)

  const mappingsSection = element('fieldset', 'mdm-mapping-list')
  mappingsSection.append(element('legend', '', 'Fuentes y claves estables'))
  for (const source of sources) {
    const existing = draftState.source_mappings.find((item) => item.source_id === source.source_id)
    const sourceLabel = element('div', 'mdm-source-map')
    sourceLabel.append(checkbox(`${source.logical_name} · ${source.rows} filas`, Boolean(existing), (checked) => {
      const next = clone(draftState)
      if (checked) next.source_mappings.push(defaultMapping(source, next.attributes))
      else next.source_mappings = next.source_mappings.filter((item) => item.source_id !== source.source_id)
      setDraft(next, true)
    }, source.source_id))
    if (existing) {
      const columns = source.columns ?? []
      const keys = document.createElement('select')
      keys.multiple = true
      keys.size = Math.min(4, Math.max(columns.length, 1))
      keys.setAttribute('aria-label', `Clave estable para ${source.logical_name}`)
      for (const column of columns.slice(0, 250)) {
        const option = element('option', '', column)
        option.value = column
        option.selected = existing.record_key_columns.includes(column)
        keys.append(option)
      }
      keys.addEventListener('change', () => {
        const selected = [...keys.options].filter((option) => option.selected).map((option) => option.value)
        const next = clone(draftState)
        next.source_mappings.find((item) => item.source_id === source.source_id).record_key_columns = selected.slice(0, 5)
        setDraft(next)
      })
      sourceLabel.append(field('Clave(s) de fila — máximo 5', keys, 'mdm-key-select'))
      for (const attribute of draftState.attributes) {
        const select = selectInput(`map-${source.source_id}-${attribute.attribute_id}`,
          columns.slice(0, 250).map((column) => ({ value: column, label: column })),
          existing.attributes[attribute.attribute_id], { placeholder: 'Sin mapear' })
        select.addEventListener('change', () => {
          const next = clone(draftState)
          next.source_mappings.find((item) => item.source_id === source.source_id).attributes[attribute.attribute_id] = select.value
          setDraft(next)
        })
        sourceLabel.append(field(`Atributo «${attribute.name}»`, select, 'mdm-column-map'))
      }
      const priority = textInput({ name: `priority-${source.source_id}`, type: 'number', min: 0, max: 100000, value: existing.priority })
      priority.addEventListener('change', () => {
        const next = clone(draftState)
        next.source_mappings.find((item) => item.source_id === source.source_id).priority = Number(priority.value)
        setDraft(next)
      })
      sourceLabel.append(field('Prioridad de supervivencia (menor = preferida)', priority))
    }
    mappingsSection.append(sourceLabel)
  }
  panel.append(mappingsSection)

  const attributes = element('div', 'mdm-attribute-list')
  attributes.append(element('h4', '', 'Atributos y reglas de supervivencia'))
  for (const attribute of draftState.attributes) {
    const row = element('article', 'mdm-attribute-card')
    const id = textInput({ name: `mdm-attr-id-${attribute.attribute_id}`, value: attribute.attribute_id, maxLength: 64 })
    const label = textInput({ name: `mdm-attr-name-${attribute.attribute_id}`, value: attribute.name, maxLength: 120 })
    id.addEventListener('change', () => {
      const nextId = id.value.trim().replace(/[^A-Za-z0-9_.-]/g, '-')
      if (!nextId || draftState.attributes.some((item) => item.attribute_id === nextId && item.attribute_id !== attribute.attribute_id)) return
      const next = clone(draftState)
      next.attributes = next.attributes.map((item) => item.attribute_id === attribute.attribute_id ? { ...item, attribute_id: nextId } : item)
      next.source_mappings = next.source_mappings.map((mapping) => {
        const value = mapping.attributes[attribute.attribute_id]
        delete mapping.attributes[attribute.attribute_id]
        if (value) mapping.attributes[nextId] = value
        return mapping
      })
      setDraft(next, true)
    })
    label.addEventListener('change', () => setDraft(updateAttribute(draftState, attribute.attribute_id, 'name', label.value.trim())))
    const dataType = selectInput(`type-${attribute.attribute_id}`, ['text', 'reference', 'number', 'date', 'boolean'], attribute.data_type)
    dataType.addEventListener('change', () => setDraft(updateAttribute(draftState, attribute.attribute_id, 'data_type', dataType.value)))
    const comparison = selectInput(`compare-${attribute.attribute_id}`, ['exact', 'normalized', 'text_similarity', 'reference_similarity', 'numeric_tolerance'], attribute.comparison)
    comparison.addEventListener('change', () => setDraft(updateAttribute(draftState, attribute.attribute_id, 'comparison', comparison.value)))
    const survival = selectInput(`survival-${attribute.attribute_id}`, ['source_priority', 'most_complete', 'most_frequent', 'latest', 'manual'], attribute.survivorship)
    survival.addEventListener('change', () => setDraft(updateAttribute(draftState, attribute.attribute_id, 'survivorship', survival.value)))
    row.append(field('ID estable', id), field('Nombre', label), field('Tipo', dataType), field('Comparación', comparison), field('Supervivencia', survival))
    row.append(
      checkbox('Obligatorio', attribute.required, (value) => setDraft(updateAttribute(draftState, attribute.attribute_id, 'required', value))),
      checkbox('Clave empresarial', attribute.business_key, (value) => setDraft(updateAttribute(draftState, attribute.attribute_id, 'business_key', value))),
      checkbox('Blocking', attribute.blocking, (value) => setDraft(updateAttribute(draftState, attribute.attribute_id, 'blocking', value))),
      checkbox('Bloqueo crítico si difiere', attribute.block_if_different, (value) => setDraft(updateAttribute(draftState, attribute.attribute_id, 'block_if_different', value))),
    )
    const blockingStrategies = element('div', 'mdm-normalization-options')
    blockingStrategies.append(element('strong', '', 'Estrategias de blocking (se combinan por unión)'))
    for (const strategy of ['exact', 'prefix', 'tokens', 'ngrams']) {
      blockingStrategies.append(checkbox(strategy, (attribute.blocking_strategies ?? []).includes(strategy), (checked) => {
        const selected = new Set(draftState.attributes.find((item) => item.attribute_id === attribute.attribute_id).blocking_strategies ?? [])
        if (checked) selected.add(strategy)
        else selected.delete(strategy)
        setDraft(updateAttribute(draftState, attribute.attribute_id, 'blocking_strategies', [...selected]))
      }))
    }
    row.append(blockingStrategies)
    const weight = textInput({ name: `weight-${attribute.attribute_id}`, type: 'number', min: 0.01, max: 100, value: attribute.weight })
    const threshold = textInput({ name: `threshold-${attribute.attribute_id}`, type: 'number', min: 0, max: 1, value: attribute.threshold, step: 0.01 })
    const tolerance = textInput({ name: `tolerance-${attribute.attribute_id}`, type: 'number', min: 0, max: 1000000000, value: attribute.numeric_tolerance })
    weight.addEventListener('change', () => setDraft(updateAttribute(draftState, attribute.attribute_id, 'weight', Number(weight.value))))
    threshold.addEventListener('change', () => setDraft(updateAttribute(draftState, attribute.attribute_id, 'threshold', Number(threshold.value))))
    tolerance.addEventListener('change', () => setDraft(updateAttribute(draftState, attribute.attribute_id, 'numeric_tolerance', Number(tolerance.value))))
    row.append(field('Peso', weight), field('Umbral de atributo', threshold), field('Tolerancia numérica', tolerance))
    const normalization = element('div', 'mdm-normalization-options')
    normalization.append(element('strong', '', 'Normalización explícita'))
    for (const rule of ['unicode_nfkc', 'strip', 'collapse_whitespace', 'casefold', 'accent_fold', 'remove_spaces', 'remove_hyphens', 'remove_punctuation']) {
      normalization.append(checkbox(rule, attribute.normalization.includes(rule), (checked) => {
        const rules = new Set(draftState.attributes.find((item) => item.attribute_id === attribute.attribute_id).normalization)
        if (checked) rules.add(rule)
        else rules.delete(rule)
        setDraft(updateAttribute(draftState, attribute.attribute_id, 'normalization', [...rules]))
      }))
    }
    row.append(normalization)
    row.append(button('Quitar atributo', 'data-native-button data-native-button--outline', () => {
      if (draftState.attributes.length <= 1) return
      const next = clone(draftState)
      next.attributes = next.attributes.filter((item) => item.attribute_id !== attribute.attribute_id)
      next.source_mappings = next.source_mappings.map((mapping) => {
        delete mapping.attributes[attribute.attribute_id]
        return mapping
      })
      setDraft(next, true)
    }))
    attributes.append(row)
  }
  attributes.append(button('Agregar atributo', 'data-native-button data-native-button--outline', () => {
    const next = clone(draftState)
    let index = next.attributes.length + 1
    while (next.attributes.some((item) => item.attribute_id === `attribute_${index}`)) index += 1
    const attribute = {
      attribute_id: `attribute_${index}`, name: `Atributo ${index}`, data_type: 'text', required: false,
      business_key: false, weight: 1, comparison: 'normalized', threshold: 0.8, blocking: false,
      blocking_strategies: [],
      block_if_different: false, normalization: ['unicode_nfkc', 'strip', 'collapse_whitespace', 'casefold'],
      numeric_tolerance: 0, survivorship: 'source_priority',
    }
    next.attributes.push(attribute)
    for (const mapping of next.source_mappings) {
      const source = sources.find((item) => item.source_id === mapping.source_id)
      if (source) mapping.attributes[attribute.attribute_id] = defaultColumn(attribute, source.columns ?? [])
    }
    setDraft(next, true)
  }))
  panel.append(attributes)
  panel.append(feedback('info', 'Las claves estables identifican filas de origen; las claves empresariales y reglas críticas controlan la comparación. Los cambios nunca modifican las fuentes originales.'))
  panel.append(button(busy ? 'Guardando…' : 'Guardar dominio', 'data-native-button', onSaveDomain, { disabled: busy || !draftState.source_mappings.length }))
  if (selectedDomain) panel.append(button('Nuevo dominio', 'data-native-button data-native-button--outline', onNewDomain, { disabled: busy }))
  return panel
}

function renderPager(total, offset, limit, onPage, busy = false) {
  const pages = Math.max(1, Math.ceil((total ?? 0) / limit))
  const page = Math.min(pages, Math.floor(offset / limit) + 1)
  const pager = element('div', 'mdm-pager')
  pager.append(element('span', '', `${(total ?? 0).toLocaleString('es-DO')} registros · página ${page} de ${pages}`))
  pager.append(button('Anterior', 'data-native-button data-native-button--outline', () => onPage(Math.max(0, offset - limit)), { disabled: busy || offset <= 0 }))
  pager.append(button('Siguiente', 'data-native-button data-native-button--outline', () => onPage(offset + limit), { disabled: busy || offset + limit >= total }))
  return pager
}

function renderOverview({ domains, domain, run, runs, runTotal, runOffset, goldenRecords, publication, busy, callbacks }) {
  const section = element('section', 'consolidation-panel mdm-overview')
  section.append(element('h2', '', 'AREX Master Data Management'))
  section.append(element('p', 'mdm-intro', 'Normaliza, compara y resuelve entidades con decisiones humanas explicables; el motor nunca fusiona candidatos automáticamente.'))
  section.append(element('p', 'mdm-active-domain', domain ? `Dominio activo: ${domain.name} · revisión ${domain.revision}` : 'Sin dominio activo.'))
  const metrics = element('div', 'consolidation-metrics')
  metrics.append(
    metric('Dominios', domains.length), metric('Fuentes del dominio', domain?.source_mappings?.length ?? 0),
    metric('Registros analizados', run?.metrics?.records_analyzed ?? '—'),
    metric('Candidatos para revisión', run?.metrics?.candidates_for_review ?? '—'),
    metric('Conflictos críticos', run?.metrics?.critical_conflicts ?? '—'),
    metric('Golden Records', goldenRecords?.total ?? 0),
    metric('Comparaciones evitadas', run?.metrics?.comparisons_avoided ?? '—'),
    metric('Dataset publicado', publication?.is_current ? 'Actual' : publication ? 'Desactualizado' : 'Sin publicar'),
  )
  section.append(metrics)
  const active = ['pending', 'running', 'cancellation_requested'].includes(run?.status)
  if (run) {
    const status = element('section', 'mdm-run-status')
    status.append(element('strong', '', `Ejecución ${run.status} · ${run.stage ?? '—'}`))
    if (run.total_count != null && run.total_count > 0) {
      const progress = document.createElement('progress')
      progress.max = 1
      progress.value = Number(run.progress ?? 0)
      progress.setAttribute('aria-label', 'Progreso medido de la etapa MDM')
      status.append(progress)
    } else {
      status.append(element('span', 'mdm-progress-indeterminate', 'Procesamiento en curso; aún no hay un total medible para esta etapa.'))
    }
    const state = run.execution_state ?? {}
    const details = [
      run.processed_count != null && run.total_count != null ? `${run.processed_count.toLocaleString('es-DO')} / ${run.total_count.toLocaleString('es-DO')} procesados` : '',
      Number.isFinite(state.elapsed_seconds) ? `${state.elapsed_seconds.toLocaleString('es-DO')} s transcurridos` : '',
      state.candidates_generated != null ? `${state.candidates_generated.toLocaleString('es-DO')} candidatos generados` : '',
    ].filter(Boolean)
    if (details.length) status.append(element('span', 'mdm-run-details', details.join(' · ')))
    for (const warning of state.warnings ?? []) status.append(feedback('warning', warning.message ?? String(warning)))
    if (run.error?.message) status.append(feedback('error', run.error.message))
    if (active) status.append(button(run.status === 'cancellation_requested' ? 'Cancelación solicitada…' : 'Cancelar ejecución', 'data-native-button data-native-button--outline', callbacks.onCancel, { disabled: busy || run.status === 'cancellation_requested' }))
    section.append(status)
  }
  if (run?.metrics?.candidate_refresh === 'incremental_candidate_reuse') {
    section.append(feedback('info', `Actualización incremental: ${run.metrics.candidates_reused ?? 0} candidatos reutilizados y ${run.metrics.candidate_pairs_recalculated ?? 0} pares recalculados.`))
  } else if (run?.metrics?.candidate_refresh === 'full_domain_rebuild') {
    section.append(feedback('info', `Reconstrucción completa del dominio: ${run.metrics.candidate_refresh_reason ?? 'no existe una base incremental compatible'}.`))
  }
  if (run?.metrics?.algorithm_version) section.append(feedback('info', `${run.metrics.algorithm_version} · ${run.metrics.candidate_pairs_scored} pares puntuados de ${run.metrics.all_pairs_comparison_count}; las puntuaciones no son probabilidades.`))
  if (run?.metrics?.candidate_search_complete === false) section.append(feedback('warning', 'La búsqueda de candidatos quedó incompleta por bloques grandes; revisa advertencias y estrategias antes de asumir cobertura total.'))
  if (runs?.length) {
    section.append(element('h3', '', 'Historial de ejecuciones'))
    section.append(dataTable(['ID', 'Estado', 'Etapa', 'Revisión', 'Candidatos', 'Inicio'], runs.map((item) => ({
      ID: item.run_id, Estado: item.status, Etapa: item.stage, Revisión: item.revision,
      Candidatos: item.metrics?.candidates_for_review ?? '—', Inicio: item.started_at ?? item.created_at,
    })), { wrapperClassName: 'native-table-wrap mdm-table', onRowClick: (row) => callbacks.onSelectRun(row.ID) }))
    section.append(renderPager(runTotal, runOffset, 25, callbacks.onRunHistoryPage, busy))
  }
  if (!domain) section.append(feedback('info', 'Crea un dominio en Entidades para comenzar.'))
  section.append(button(active ? 'Ejecución activa' : busy ? 'Encolando…' : 'Generar candidatos', 'data-native-button', callbacks.onRun, { disabled: busy || active || !domain }))
  return section
}

function metric(label, value) {
  const card = element('article', 'consolidation-metric')
  card.append(element('span', '', label), element('strong', '', typeof value === 'number' ? value.toLocaleString('es-DO') : String(value)), element('small', '', 'En este dominio'))
  return card
}

function renderNormalization({ sources, domain, preview, previewOffset, busy, callbacks }) {
  const panel = element('section', 'consolidation-panel mdm-normalization')
  panel.append(element('h3', '', 'Previsualización de normalización'))
  if (!domain) return panel.append(feedback('info', 'Crea un dominio antes de previsualizar reglas.')), panel
  const sourcesMapped = domain.source_mappings
  const source = selectInput('mdm-preview-source', sourcesMapped.map((item) => ({
    value: item.source_id, label: sources.find((entry) => entry.source_id === item.source_id)?.logical_name ?? item.source_id,
  })), callbacks.sourceId)
  source.addEventListener('change', () => callbacks.onSourceChange(source.value))
  const mapping = sourcesMapped.find((item) => item.source_id === callbacks.sourceId) ?? sourcesMapped[0]
  const attribute = selectInput('mdm-preview-attribute', domain.attributes.map((item) => ({ value: item.attribute_id, label: item.name })), callbacks.attributeId)
  attribute.addEventListener('change', () => callbacks.onAttributeChange(attribute.value))
  panel.append(field('Fuente', source), field('Atributo', attribute), button(busy ? 'Calculando…' : 'Previsualizar', 'data-native-button', callbacks.onPreview, { disabled: busy || !mapping }))
  if (preview?.rows) {
    panel.append(dataTable(['Valor original', 'Valor normalizado'], preview.rows.map((row) => ({ 'Valor original': row.original, 'Valor normalizado': row.normalized })), { wrapperClassName: 'native-table-wrap mdm-table' }))
    panel.append(renderPager(preview.total, previewOffset, 50, callbacks.onPreviewPage, busy))
  }
  return panel
}

function renderCandidates({ candidates, total, offset, filters = {}, sources = [], busy, callbacks }) {
  const section = element('section', 'mdm-candidate-list')
  const search = textInput({ name: 'mdm-candidate-search', value: filters.search ?? '', placeholder: 'Buscar en atributos o fuentes', maxLength: 100 })
  const status = selectInput('mdm-candidate-status', [
    { value: '', label: 'Todos los estados' }, 'pending', 'blocked', 'confirmed', 'rejected', 'related', 'deferred',
  ], filters.status ?? '')
  const strategy = selectInput('mdm-candidate-strategy', [
    { value: '', label: 'Todas las estrategias' }, 'exact', 'prefix', 'tokens', 'ngram', 'compound',
  ], filters.strategy ?? '')
  const source = selectInput('mdm-candidate-source', [
    { value: '', label: 'Todas las fuentes' },
    ...sources.map((item) => ({ value: item.source_id, label: item.logical_name ?? item.filename ?? item.source_id })),
  ], filters.source_id ?? '')
  const contradiction = selectInput('mdm-candidate-contradiction', [
    { value: '', label: 'Con o sin contradicción' }, { value: 'true', label: 'Con contradicción' },
    { value: 'false', label: 'Sin contradicción' },
  ], filters.has_contradiction ?? '')
  const minScore = textInput({ name: 'mdm-candidate-min-score', type: 'number', min: 0, max: 1, step: 0.01, value: filters.min_score ?? '' })
  const maxScore = textInput({ name: 'mdm-candidate-max-score', type: 'number', min: 0, max: 1, step: 0.01, value: filters.max_score ?? '' })
  const updateDraft = () => callbacks.onCandidateFilterDraft?.({
    search: search.value, status: status.value, strategy: strategy.value, source_id: source.value,
    has_contradiction: contradiction.value, min_score: minScore.value, max_score: maxScore.value,
  })
  for (const control of [search, status, strategy, source, contradiction, minScore, maxScore]) {
    control.addEventListener('change', updateDraft)
  }
  const filterPanel = element('section', 'mdm-execution-limits')
  filterPanel.append(field('Texto', search), field('Estado', status), field('Blocking', strategy), field('Fuente', source),
    field('Contradicción', contradiction), field('Puntuación mínima', minScore), field('Puntuación máxima', maxScore),
    button('Aplicar filtros', 'data-native-button data-native-button--outline', () => callbacks.onCandidateFiltersChange?.({
      search: search.value.trim(), status: status.value, strategy: strategy.value, source_id: source.value,
      has_contradiction: contradiction.value, min_score: minScore.value, max_score: maxScore.value,
    }), { disabled: busy }))
  section.append(filterPanel)
  if (!candidates.length) section.append(feedback('info', 'No hay candidatos en esta página. Ejecuta el análisis o revisa los filtros.'))
  for (const candidate of candidates) {
    const card = element('article', 'mdm-candidate-card')
    const title = element('div', 'mdm-candidate-heading')
    title.append(element('strong', '', `${candidate.left?.source_name ?? candidate.left?.source_id} ↔ ${candidate.right?.source_name ?? candidate.right?.source_id}`))
    title.append(element('span', `mdm-status mdm-status--${candidate.status}`, `Puntuación ${Math.round(candidate.score * 100)}/100 · ${candidate.status}`))
    if (candidate.reused) title.append(element('span', 'mdm-status mdm-status--reused', 'Candidato conservado de ejecución compatible'))
    card.append(title)
    if (candidate.blocking_evidence?.length) {
      card.append(element('p', 'mdm-blocking-evidence', `Generado por: ${candidate.blocking_evidence.join(', ')}`))
    }
    const rows = []
    for (const evidence of candidate.evidence ?? []) rows.push({
      Atributo: evidence.name, Izquierda: evidence.left_value ?? '—', Derecha: evidence.right_value ?? '—',
      'Puntuación atributo': evidence.score, Peso: evidence.weight,
    })
    card.append(dataTable(['Atributo', 'Izquierda', 'Derecha', 'Puntuación atributo', 'Peso'], rows, { wrapperClassName: 'native-table-wrap mdm-table' }))
    if (candidate.contradictions?.length) card.append(feedback('error', `Bloqueado por contradicción crítica: ${candidate.contradictions.map((item) => item.name).join(', ')}.`))
    if (candidate.missing_attributes?.length) card.append(feedback('warning', `Atributos sin comparación: ${candidate.missing_attributes.join(', ')}.`))
    if (candidate.missing_required_attributes?.length) card.append(feedback('warning', `Datos obligatorios ausentes; no es una recomendación fuerte: ${candidate.missing_required_attributes.join(', ')}.`))
    const actions = element('div', 'mdm-decision-actions')
    for (const [decision, label] of [
      ['duplicate', 'Confirmar identidad'], ['not_match', 'No coincide'], ['alias', 'Alias'],
      ['equivalent', 'Equivalencia'], ['oem_reference', 'Referencia OEM'], ['substitution', 'Sustitución'],
      ['compatible', 'Compatibilidad'], ['defer', 'Posponer'],
    ]) actions.append(button(label, decision === 'duplicate' ? 'data-native-button' : 'data-native-button data-native-button--outline',
      () => callbacks.onDecision(candidate.candidate_id, decision), { disabled: busy || (decision === 'duplicate' && candidate.status === 'blocked') }))
    card.append(actions)
    section.append(card)
  }
  section.append(renderPager(total, offset, 25, callbacks.onPage, busy))
  return section
}

function renderDictionaryForm(domain, onSave) {
  const form = element('form', 'mdm-dictionary-form')
  const attribute = selectInput('mdm-dict-attribute', (domain?.attributes ?? []).map((item) => ({ value: item.attribute_id, label: item.name })), '')
  const original = textInput({ name: 'mdm-dict-original', placeholder: 'Valor observado', required: true, maxLength: 300 })
  const normalized = textInput({ name: 'mdm-dict-normalized', placeholder: 'Valor canónico', required: true, maxLength: 300 })
  const type = selectInput('mdm-dict-type', ['alias', 'synonym', 'unit', 'abbreviation', 'brand', 'family', 'reference'], 'alias')
  const evidence = textInput({ name: 'mdm-dict-evidence', placeholder: 'Evidencia / motivo', maxLength: 500 })
  form.append(field('Atributo', attribute), field('Valor original', original), field('Valor normalizado', normalized), field('Tipo', type), field('Evidencia', evidence))
  form.append(button('Guardar equivalencia', 'data-native-button', null, { type: 'submit' }))
  form.addEventListener('submit', (event) => {
    event.preventDefault()
    onSave({ attribute_id: attribute.value, original_value: original.value, normalized_value: normalized.value,
      equivalence_type: type.value, evidence: evidence.value })
  })
  return form
}

export function renderMdmWorkspace({
  project, sources, domains, domain, draft, subtab, run, runs, runTotal, runOffset = 0,
  candidates, candidateTotal, candidateOffset = 0, candidateFilters, goldenRecords, goldenOffset = 0, selectedMasterId,
  members, memberOffset = 0, relations, relationOffset = 0, dictionary, dictionaryOffset = 0, audit, auditOffset = 0,
  preview, previewOffset = 0, publication, busy, callbacks,
}) {
  const root = element('section', 'consolidation-mdm')
  root.append(element('h2', '', 'Datos Maestros'))
  root.append(feedback('info', project?.storage_mode === 'persistent'
    ? 'Proyecto persistente. Las fuentes permanecen intactas; los Golden Records son derivados y cada decisión queda auditada.'
    : 'Guarda el proyecto en PostgreSQL para habilitar dominios y persistencia MDM.'))
  const nav = element('nav', 'mdm-subtabs')
  nav.setAttribute('aria-label', 'Secciones de Datos Maestros')
  for (const [id, label] of SECTIONS) {
    const tab = button(label, `consolidation-tab${subtab === id ? ' consolidation-tab--active' : ''}`, () => callbacks.onSubtab(id))
    tab.setAttribute('role', 'tab')
    tab.setAttribute('aria-selected', String(subtab === id))
    nav.append(tab)
  }
  root.append(nav)
  if (!domains.length && subtab !== 'entities') root.append(feedback('info', 'Crea un dominio de entidades para comenzar.'))
  if (subtab === 'summary') root.append(renderOverview({ domains, domain, run, runs, runTotal, runOffset, goldenRecords, publication, busy, callbacks }))
  if (subtab === 'entities' || subtab === 'rules') {
    const selector = element('section', 'consolidation-panel mdm-domain-selector')
    const options = domains.map((item) => ({ value: item.domain_id, label: `${item.name} · rev. ${item.revision}` }))
    const select = selectInput('mdm-domain-select', options, domain?.domain_id, { placeholder: 'Selecciona dominio' })
    select.addEventListener('change', () => callbacks.onSelectDomain(select.value))
    selector.append(field('Dominio activo', select))
    root.append(selector)
    root.append(renderDomainEditor({ sources, domain, draft, busy, onDraftChange: callbacks.onDraftChange,
      onSaveDomain: callbacks.onSaveDomain, onNewDomain: callbacks.onNewDomain }))
  }
  if (subtab === 'normalization') root.append(renderNormalization({ sources, domain, preview, previewOffset, busy, callbacks }))
  if (subtab === 'matches') {
    const panel = element('section', 'consolidation-panel')
    panel.append(element('h3', '', 'Bandeja de revisión'))
    if (!run) panel.append(feedback('info', 'Genera candidatos desde Resumen. La revisión no fusiona automáticamente.'))
    else panel.append(feedback('info', `Ejecución ${run.run_id} · ${run.status} · ${run.metrics?.algorithm_version ?? ''}`))
    panel.append(renderCandidates({ candidates, total: candidateTotal, offset: candidateOffset,
      filters: candidateFilters, sources, busy, callbacks }))
    root.append(panel)
  }
  if (subtab === 'golden') {
    const panel = element('section', 'consolidation-panel')
    panel.append(element('h3', '', 'Golden Records'))
    panel.append(dataTable(['ID maestro', 'Estado', 'Miembros', 'Revisión', 'Atributos / conflictos'], goldenRecords.records.map((record) => ({
      'ID maestro': record.master_id, Estado: record.status, Miembros: record.member_count, Revisión: record.revision,
      'Atributos / conflictos': `${Object.entries(record.attributes ?? {}).map(([id, value]) => `${id}: ${value?.value ?? '—'}`).join(' · ')}${record.conflicts?.length ? ` · ${record.conflicts.length} conflicto(s)` : ''}`,
    })), { wrapperClassName: 'native-table-wrap mdm-table', onRowClick: (record) => callbacks.onSelectMaster(record['ID maestro']) }))
    panel.append(renderPager(goldenRecords.total, goldenOffset, 50, callbacks.onGoldenPage, busy))
    if (selectedMasterId) {
      panel.append(element('h4', '', `Miembros · ${selectedMasterId}`))
      panel.append(dataTable(['Fuente', 'Clave de origen', 'Hash de origen', 'Atributos originales'], members.members.map((member) => ({
        Fuente: member.record.source_name ?? member.source_id, 'Clave de origen': member.record_key,
        'Hash de origen': member.source_fingerprint, 'Atributos originales': member.record.attributes,
      })), { wrapperClassName: 'native-table-wrap mdm-table' }))
      panel.append(renderPager(members.total, memberOffset, 50, callbacks.onMemberPage, busy))
      const record = goldenRecords.records.find((item) => item.master_id === selectedMasterId)
      const attrs = domain?.attributes ?? []
      if (record && attrs.length) {
        const overrideForm = element('form', 'mdm-override-form')
        const attribute = selectInput('mdm-override-attribute', attrs.map((item) => ({ value: item.attribute_id, label: item.name })), attrs[0].attribute_id)
        const value = textInput({ name: 'mdm-override-value', placeholder: 'Valor maestro confirmado', maxLength: 500 })
        const reason = textInput({ name: 'mdm-override-reason', placeholder: 'Motivo obligatorio', required: true, maxLength: 500 })
        overrideForm.append(field('Atributo', attribute), field('Valor', value), field('Motivo', reason))
        overrideForm.append(button('Guardar corrección auditada', 'data-native-button', null, { type: 'submit' }))
        overrideForm.addEventListener('submit', (event) => {
          event.preventDefault()
          callbacks.onOverride({ master_id: selectedMasterId, expected_revision: record.revision,
            attribute_id: attribute.value, value: value.value, reason: reason.value })
        })
        panel.append(overrideForm)
        for (const member of members.members) panel.append(button(`Separar ${member.record.source_name ?? member.source_id} · ${member.record_key}`,
          'data-native-button data-native-button--outline', () => callbacks.onRemoveMember({
            master_id: selectedMasterId, source_id: member.source_id, record_key: member.record_key, expected_revision: record.revision,
          }), { disabled: busy }))
      }
    }
    panel.append(button('Publicar dataset maestro', 'data-native-button', callbacks.onPublish, { disabled: busy || !domain || !goldenRecords.total }))
    if (publication) panel.append(feedback(publication.is_current ? 'success' : 'warning',
      `Fuente ${publication.source_id} · SHA-256 ${publication.semantic_sha256} · revisión ${publication.revision}${publication.is_current ? '' : ' · requiere republicación'}`))
    root.append(panel)
  }
  if (subtab === 'relations') {
    const panel = element('section', 'consolidation-panel')
    panel.append(element('h3', '', 'Alias, equivalencias y relaciones'))
    panel.append(feedback('info', 'Alias, referencias OEM, equivalencias y sustituciones son relaciones distintas; equivalencia o similitud no fusiona registros maestros.'))
    if (domain) panel.append(renderDictionaryForm(domain, callbacks.onSaveDictionary))
    panel.append(dataTable(['Atributo', 'Original', 'Normalizado', 'Tipo', 'Evidencia', 'Revisión'], dictionary.entries.map((entry) => ({
      Atributo: entry.attribute_id, Original: entry.original_value, Normalizado: entry.normalized_value,
      Tipo: entry.equivalence_type, Evidencia: entry.evidence, Revisión: entry.revision,
    })), { wrapperClassName: 'native-table-wrap mdm-table' }))
    panel.append(renderPager(dictionary.total, dictionaryOffset, 50, callbacks.onDictionaryPage, busy))
    for (const entry of dictionary.entries) panel.append(button(`Desactivar ${entry.original_value} → ${entry.normalized_value}`,
      'data-native-button data-native-button--outline', () => callbacks.onDeactivateDictionary(entry.entry_id), { disabled: busy }))
    panel.append(dataTable(['Tipo', 'Dirigida', 'Registro A', 'Registro B', 'Estado'], relations.relations.map((relation) => ({
      Tipo: relation.relation_type, Dirigida: relation.directed ? 'Sí' : 'No',
      'Registro A': `${relation.left_source_id} · ${relation.left_record_key}`,
      'Registro B': `${relation.right_source_id} · ${relation.right_record_key}`, Estado: relation.status,
    })), { wrapperClassName: 'native-table-wrap mdm-table' }))
    panel.append(renderPager(relations.total, relationOffset, 50, callbacks.onRelationPage, busy))
    for (const relation of relations.relations) panel.append(button(`Revertir ${relation.relation_type} · ${relation.relation_id}`,
      'data-native-button data-native-button--outline', () => callbacks.onRemoveRelation(relation.relation_id), { disabled: busy }))
    root.append(panel)
  }
  if (subtab === 'audit') {
    const panel = element('section', 'consolidation-panel')
    panel.append(element('h3', '', 'Auditoría append-only'))
    panel.append(dataTable(['Fecha', 'Usuario', 'Acción', 'Sujeto', 'Detalles'], audit.events.map((event) => ({
      Fecha: event.created_at, Usuario: event.actor_id, Acción: event.action, Sujeto: event.subject_id, Detalles: event.details,
    })), { wrapperClassName: 'native-table-wrap mdm-table' }))
    panel.append(renderPager(audit.total, auditOffset, 50, callbacks.onAuditPage, busy))
    root.append(panel)
  }
  return root
}
