import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'

const statusLabels = {
  draft: 'Borrador', in_validation: 'En validación', validated: 'Validado',
  published: 'Publicado', stale: 'Desactualizado', archived: 'Archivado',
}

function renderDraftForm({ project, busy, onCreate }) {
  const form = element('form', 'registry-draft-form')
  const name = textInput({ name: 'name', required: true, maxLength: 120, placeholder: 'Ej. Modelo comercial regional' })
  const description = textInput({ name: 'description', maxLength: 1000, placeholder: 'Propósito y alcance del modelo' })
  const category = selectInput('category', [
    { value: 'ventas', label: 'Ventas' }, { value: 'inventario', label: 'Inventario' },
    { value: 'compras', label: 'Compras' }, { value: 'finanzas', label: 'Finanzas' },
    { value: 'operaciones', label: 'Operaciones' }, { value: 'general', label: 'General' },
  ], 'general')
  form.append(field('Nombre del modelo', name), field('Descripción', description), field('Categoría', category))
  const actions = element('div', 'consolidation-actions')
  actions.append(button(busy ? 'Creando…' : 'Crear borrador', 'data-native-button', null, {
    type: 'submit', disabled: busy || !project || project.storage_mode !== 'persistent',
  }))
  form.append(actions)
  form.addEventListener('submit', (event) => {
    event.preventDefault()
    if (!name.value.trim()) return
    onCreate({ name: name.value.trim(), description: description.value.trim(), category: category.value })
  })
  return form
}

function renderModelDetail({ selected, version, busy, onVersion, onValidate, onPublish, onArchive }) {
  const section = element('section', 'consolidation-panel registry-detail')
  if (!selected) {
    section.append(element('h2', '', 'Detalle del modelo'))
    section.append(feedback('info', 'Selecciona un modelo para consultar su validación, fuentes y versiones publicadas.'))
    return section
  }
  section.append(element('h2', '', selected.name))
  section.append(element('p', 'registry-description', selected.description || 'Sin descripción.'))
  section.append(element('p', 'data-native-privacy', `Categoría: ${selected.category} · Estado: ${statusLabels[selected.status] ?? selected.status} · ${selected.version_count ?? 0} versiones · revisión ${selected.revision}`))
  if (selected.status === 'stale') section.append(feedback('warning', 'El proyecto de origen cambió. Las versiones publicadas siguen inmutables; valida para preparar una nueva publicación.'))
  const versions = selected.versions ?? []
  if (versions.length) {
    const versionPicker = selectInput('registry-version', versions.map((item) => ({
      value: String(item.version), label: `Versión ${item.version} · ${new Date(item.published_at).toLocaleString('es')}`,
    })), String(version?.version ?? versions[0].version))
    versionPicker.addEventListener('change', () => onVersion(Number(versionPicker.value)))
    section.append(field('Versión inmutable', versionPicker))
  }
  const actions = element('div', 'consolidation-actions registry-actions')
  if (selected.status !== 'archived') {
    actions.append(button(busy ? 'Validando…' : 'Validar proyecto actual', 'data-native-button data-native-button--outline', onValidate, { disabled: busy || selected.status === 'in_validation' }))
    if (selected.status === 'validated') {
      actions.append(button(busy ? 'Publicando…' : 'Publicar nueva versión', 'data-native-button', onPublish, { disabled: busy }))
    }
    actions.append(button('Archivar', 'data-native-button data-native-button--subtle', onArchive, { disabled: busy }))
  }
  section.append(actions)

  const validation = selected.validation ?? {}
  if (validation.valid !== undefined) {
    const blockers = validation.blockers ?? []
    const warnings = validation.warnings ?? []
    section.append(feedback(blockers.length ? 'error' : 'success',
      blockers.length ? `Validación bloqueada: ${blockers.length} hallazgos críticos.` : `Validación superada con ${warnings.length} advertencias; la publicación requiere aceptación explícita.`))
    for (const finding of blockers.slice(0, 20)) section.append(element('p', 'registry-finding registry-finding--error', finding.message ?? finding.code))
    for (const finding of warnings.slice(0, 20)) section.append(element('p', 'registry-finding registry-finding--warning', finding.message ?? finding.code))
  }

  const snapshot = version?.snapshot
  if (snapshot) {
    const registryInfo = snapshot.model_registry ?? {}
    section.append(element('h3', '', `Versión ${version.version} · ${registryInfo.name ?? selected.name}`))
    section.append(element('p', 'data-native-privacy', `Publicada ${new Date(version.published_at).toLocaleString('es')} · SHA-256 ${version.snapshot_sha256}`))
    const sourceRows = (snapshot.sources ?? []).map((source) => ({
      Fuente: source.logical_name, Filas: source.rows, Columnas: source.columns?.length ?? 0,
      Formato: source.artifact_format, Procedencia: source.source_kind,
    }))
    section.append(element('h3', '', 'Fuentes de la versión'))
    section.append(dataTable(['Fuente', 'Filas', 'Columnas', 'Formato', 'Procedencia'], sourceRows, { emptyText: 'La versión no contiene fuentes.' }))
    const semantic = snapshot.semantic_catalog ?? {}
    section.append(element('h3', '', 'Capacidades semánticas'))
    section.append(element('p', 'data-native-privacy', `${semantic.measures?.length ?? 0} medidas · ${semantic.dimensions?.length ?? 0} dimensiones · ${semantic.hierarchies?.length ?? 0} jerarquías`))
    section.append(element('p', 'data-native-privacy', `Módulos contemplados en el contrato futuro: ${(version.validation?.module_contracts ?? validation.module_contracts ?? []).join(', ') || 'sin contratos declarados'}. No implica que sus integraciones estén activas.`))
    section.append(element('h3', '', `Relaciones confirmadas (${snapshot.relationships?.filter((item) => item.status === 'confirmed').length ?? 0})`))
    const relationships = (snapshot.relationships ?? []).map((item) => ({
      Relación: item.name ?? item.relationship_id,
      Origen: item.source_table_name ?? item.source_id,
      Destino: item.target_table_name ?? item.target_id,
      Cardinalidad: item.cardinality, Estado: item.status,
    }))
    section.append(dataTable(['Relación', 'Origen', 'Destino', 'Cardinalidad', 'Estado'], relationships, { emptyText: 'Sin relaciones declaradas.' }))
    const pipelines = (snapshot.pipelines ?? []).map((item) => ({
      Transformación: item.name ?? item.pipeline_id, Estado: item.status,
      Pasos: item.operations?.length ?? 0, Dependencias: item.dependencies?.length ?? 0,
    }))
    section.append(element('h3', '', 'Transformaciones versionadas'))
    section.append(dataTable(['Transformación', 'Estado', 'Pasos', 'Dependencias'], pipelines, { emptyText: 'Sin transformaciones declaradas.' }))
    if (version.validation?.quality?.sources?.length) {
      section.append(element('h3', '', 'Calidad de la publicación'))
      const qualityRows = version.validation.quality.sources.map((item) => ({
        Fuente: item.source_id, Reglas: item.rules_total, Aprobadas: item.rules_passed, Incumplidas: item.rules_failed,
      }))
      section.append(dataTable(['Fuente', 'Reglas', 'Aprobadas', 'Incumplidas'], qualityRows))
    }
  }
  if (versions.length) {
    section.append(element('h3', '', 'Historial de publicaciones'))
    const historyRows = versions.map((item) => ({
      Versión: item.version, 'Revisión origen': item.source_revision,
      Publicada: new Date(item.published_at).toLocaleString('es'), 'Hash snapshot': item.snapshot_sha256,
    }))
    section.append(dataTable(['Versión', 'Revisión origen', 'Publicada', 'Hash snapshot'], historyRows, { emptyText: 'Aún no hay publicaciones.' }))
  }
  return section
}

export function renderModelRegistry({
  project, items = [], total = 0, offset = 0, limit = 25, search = '', status = '', category = '', after = '', before = '',
  selected = null, version = null, versions = [], busy = false, onSearch, onStatus,
  onPage, onSelect, onCreate, onVersion, onValidate, onPublish, onArchive,
}) {
  const root = element('div', 'registry-workspace')
  const heading = element('section', 'consolidation-panel')
  heading.append(element('h2', '', 'Modelos Guardados'))
  heading.append(element('p', '', 'Publica snapshots versionados y recupera modelos autorizados sin modificar las fuentes de origen.'))
  if (!project) heading.append(feedback('info', 'Selecciona un proyecto persistente para preparar un borrador de modelo empresarial.'))
  else if (project.storage_mode !== 'persistent') heading.append(feedback('warning', 'Guarda el proyecto en PostgreSQL antes de publicarlo. Guardar un proyecto no lo publica automáticamente.'))
  else heading.append(element('p', 'data-native-privacy', `Proyecto actual: ${project.name} · revisión ${project.version}`))
  heading.append(renderDraftForm({ project, busy, onCreate }))
  root.append(heading)

  const browser = element('section', 'consolidation-panel registry-browser')
  browser.append(element('h2', '', 'Catálogo empresarial'))
  const filters = element('div', 'registry-filters')
  const searchInput = textInput({ name: 'model-search', value: search, type: 'search', maxLength: 120, placeholder: 'Buscar nombre, categoría o descripción' })
  const statusInput = selectInput('model-status', [
    { value: '', label: 'Todos los estados' }, ...Object.entries(statusLabels).map(([value, label]) => ({ value, label })),
  ], status)
  const categoryInput = textInput({ name: 'model-category', value: category, maxLength: 80, placeholder: 'Ej. ventas' })
  const afterInput = textInput({ name: 'published-after', value: after, type: 'date' })
  const beforeInput = textInput({ name: 'published-before', value: before, type: 'date' })
  filters.append(
    field('Buscar', searchInput), field('Estado', statusInput), field('Categoría', categoryInput),
    field('Publicado desde', afterInput), field('Publicado hasta', beforeInput),
  )
  filters.append(button('Buscar', 'data-native-button data-native-button--outline', () => onSearch(searchInput.value.trim(), {
    status: statusInput.value, category: categoryInput.value.trim(), after: afterInput.value, before: beforeInput.value,
  }), { disabled: busy }))
  filters.append(button('Actualizar', 'data-native-button data-native-button--subtle', onPage, { disabled: busy }))
  browser.append(filters)
  if (busy && !items.length) browser.append(feedback('info', 'Cargando catálogo…'))
  else if (!items.length) browser.append(feedback('info', 'No hay modelos para estos filtros. Los borradores solo aparecen después de crear uno desde un proyecto persistente.'))
  else {
    const rows = items.map((item) => ({
      Modelo: item.name, Categoría: item.category, Estado: statusLabels[item.status] ?? item.status,
      Versión: item.current_version ?? '—', Revisiones: item.version_count ?? 0,
      Actualizado: new Date(item.updated_at).toLocaleString('es'),
    }))
    const table = dataTable(['Modelo', 'Categoría', 'Estado', 'Versión', 'Revisiones', 'Actualizado'], rows, {
      onRowClick: (row) => {
        const index = rows.indexOf(row)
        if (index >= 0) onSelect(items[index])
      },
      emptyText: 'No hay modelos disponibles.',
    })
    browser.append(table)
    const pages = Math.max(1, Math.ceil(total / limit))
    const currentPage = Math.floor(offset / limit) + 1
    const pagination = element('div', 'data-native-pagination')
    pagination.append(element('span', '', `${total.toLocaleString('es')} modelos`))
    const controls = element('div', 'data-native-pagination-controls')
    controls.append(button('‹', 'data-native-page-button', () => onPage(Math.max(0, offset - limit)), { disabled: busy || currentPage <= 1, ariaLabel: 'Página anterior' }))
    controls.append(element('span', '', `Página ${currentPage} de ${pages}`))
    controls.append(button('›', 'data-native-page-button', () => onPage(offset + limit), { disabled: busy || currentPage >= pages, ariaLabel: 'Página siguiente' }))
    pagination.append(controls)
    browser.append(pagination)
  }
  root.append(browser)
  root.append(renderModelDetail({
    selected, version, versions, busy, onVersion, onValidate, onPublish, onArchive,
  }))
  return root
}