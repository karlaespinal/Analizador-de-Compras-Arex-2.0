import { button, dataTable, element, feedback, field, selectInput, textInput } from '../core/dom.js'

const QUALITY_TYPES = [
  { value: 'required', label: 'Campo obligatorio' },
  { value: 'unique', label: 'Valor único' },
  { value: 'range', label: 'Rango numérico' },
  { value: 'allowed_values', label: 'Lista permitida' },
  { value: 'length', label: 'Longitud de texto' },
  { value: 'regex', label: 'Formato de texto' },
  { value: 'date_valid', label: 'Fecha válida' },
  { value: 'compare_columns', label: 'Comparar columnas' },
  { value: 'exists_in_table', label: 'Existe en fuente' },
]

const OPERATION_TYPES = [
  { value: 'trim', label: 'Eliminar espacios' },
  { value: 'lower', label: 'Convertir a minúsculas' },
  { value: 'upper', label: 'Convertir a mayúsculas' },
  { value: 'filter', label: 'Filtrar filas' },
  { value: 'sort', label: 'Ordenar filas' },
  { value: 'select_columns', label: 'Seleccionar columnas' },
  { value: 'rename_column', label: 'Renombrar columna' },
  { value: 'drop_columns', label: 'Eliminar columna' },
  { value: 'duplicate_column', label: 'Duplicar columna' },
  { value: 'cast_column', label: 'Convertir tipo' },
  { value: 'replace_values', label: 'Reemplazar valores' },
  { value: 'fill_null', label: 'Completar nulos' },
  { value: 'drop_duplicates', label: 'Eliminar duplicados' },
  { value: 'drop_empty_rows', label: 'Eliminar filas vacías' },
  { value: 'round', label: 'Redondear número' },
  { value: 'split_column', label: 'Separar columna' },
  { value: 'concat_columns', label: 'Concatenar columnas' },
  { value: 'date_part', label: 'Extraer componente de fecha' },
  { value: 'group_by', label: 'Agrupar y agregar' },
  { value: 'calculated_column', label: 'Columna calculada' },
  { value: 'join', label: 'Combinar tablas' },
  { value: 'append', label: 'Anexar tabla' },
]

function selected(select) {
  return select?.value ?? ''
}

function sourceOptions(sources) {
  return sources.map((source) => ({
    value: source.source_id,
    label: `${source.logical_name} · ${source.rows} filas${source.source_kind === 'derived' ? ' · derivado' : ''}`,
  }))
}

function textControl(name, label, options = {}) {
  return field(label, textInput({ name, ...options }), 'consolidation-config-field')
}

function buildOperationForm(sources, draft, editingStep, onDraftChange, onEditStep, busy) {
  const form = element('form', 'data-native-card consolidation-operation-form')
  const type = selectInput('operation_type', OPERATION_TYPES, 'trim')
  const primary = sources.find((source) => source.source_id === draft?.source_ids?.[0]) ?? sources[0]
  const columns = (primary?.columns ?? []).map((column) => ({ value: column, label: column }))
  const column = selectInput('column', columns, columns[0]?.value, { placeholder: 'Columna' })
  const secondColumn = selectInput('second_column', columns, '', { placeholder: 'Opcional / segunda columna' })
  const secondarySources = sources.filter((source) => source.source_id !== primary?.source_id)
  const secondary = selectInput('secondary_source', sourceOptions(secondarySources), secondarySources[0]?.source_id, { placeholder: 'Fuente secundaria' })
  const filterOperator = selectInput('filter_operator', [
    { value: 'eq', label: 'igual a' }, { value: 'ne', label: 'distinto de' },
    { value: 'gt', label: 'mayor que' }, { value: 'gte', label: 'mayor o igual' },
    { value: 'lt', label: 'menor que' }, { value: 'lte', label: 'menor o igual' },
    { value: 'contains', label: 'contiene texto' }, { value: 'is_null', label: 'es nulo' },
    { value: 'not_null', label: 'no es nulo' },
  ], 'eq')
  const joinType = selectInput('join_type', [
    { value: 'inner', label: 'INNER' }, { value: 'left', label: 'LEFT' },
    { value: 'right', label: 'RIGHT' }, { value: 'full', label: 'FULL OUTER' },
    { value: 'left_semi', label: 'LEFT SEMI' }, { value: 'left_anti', label: 'LEFT ANTI' },
  ], 'left')
  const castType = selectInput('cast_type', [
    { value: 'string', label: 'Texto' }, { value: 'integer', label: 'Entero' },
    { value: 'number', label: 'Número decimal' }, { value: 'date', label: 'Fecha' },
    { value: 'boolean', label: 'Booleano' },
  ], 'string')
  const appendMode = selectInput('append_mode', [
    { value: 'by_name', label: 'Anexar por nombre' }, { value: 'by_position', label: 'Anexar por posición' },
  ], 'by_name')
  const confirmPosition = textInput({ name: 'confirm_position', type: 'checkbox' })
  const stepName = textInput({ name: 'step_name', placeholder: 'Nombre del paso' })
  const groupFunction = selectInput('group_function', [
    { value: 'sum', label: 'SUM' }, { value: 'count', label: 'COUNT' },
    { value: 'count_distinct', label: 'COUNT DISTINCT' }, { value: 'avg', label: 'AVG' },
    { value: 'min', label: 'MIN' }, { value: 'max', label: 'MAX' },
    { value: 'median', label: 'MEDIAN' }, { value: 'std', label: 'Desviación estándar' },
  ], 'sum')
  const datePart = selectInput('date_part', [
    { value: 'year', label: 'Año' }, { value: 'quarter', label: 'Trimestre' },
    { value: 'month', label: 'Mes' }, { value: 'day', label: 'Día' }, { value: 'weekday', label: 'Día de semana' },
  ], 'month')
  const controls = element('div', 'consolidation-operation-fields')
  controls.append(field('Columna', column, 'consolidation-config-field'))
  controls.append(field('Segunda columna / agregación', secondColumn, 'consolidation-config-field'))
  controls.append(textControl('value', 'Valor / reemplazo', { placeholder: 'Conservar ceros iniciales como texto' }))
  controls.append(textControl('new_name', 'Nombre de salida', { placeholder: 'Nombre de columna' }))
  controls.append(textControl('expression', 'Expresión segura', { placeholder: 'Stock * Costo_unitario' }))
  controls.append(field('Operador', filterOperator, 'consolidation-config-field'))
  controls.append(field('Tipo', castType, 'consolidation-config-field'))
  controls.append(field('Agregación', groupFunction, 'consolidation-config-field'))
  controls.append(field('Parte de fecha', datePart, 'consolidation-config-field'))
  controls.append(textControl('delimiter', 'Delimitador', { placeholder: '-' }))
  controls.append(field('Fuente secundaria', secondary, 'consolidation-config-field'))
  const rightColumns = selectInput('right_column', [], '')
  const rightColumns2 = selectInput('right_column_2', [], '', { placeholder: 'Segunda clave (opcional)' })
  const rightOutputColumn = selectInput('right_output_column', [], '')
  const updateRightColumns = () => {
    const source = sources.find((item) => item.source_id === selected(secondary))
    const options = (source?.columns ?? []).map((name) => {
      const option = element('option', '', name)
      option.value = name
      return option
    })
    rightColumns.replaceChildren(...options.map((option) => option.cloneNode(true)))
    rightColumns2.replaceChildren(element('option', '', 'Opcional'), ...options.map((option) => option.cloneNode(true)))
    rightColumns2.options[0].value = ''
    rightColumns2.options[0].disabled = true
    rightOutputColumn.replaceChildren(...options.map((option) => option.cloneNode(true)))
    rightColumns.value = source?.columns?.[0] ?? ''
    rightColumns2.value = ''
    rightOutputColumn.value = source?.columns?.find((name) => name !== rightColumns.value) ?? source?.columns?.[0] ?? ''
  }
  secondary.addEventListener('change', updateRightColumns)
  updateRightColumns()
  if (editingStep) {
    const params = editingStep.parameters ?? {}
    type.value = editingStep.type
    column.value = params.column ?? params.columns?.[0] ?? params.left_columns?.[0] ?? columns[0]?.value ?? ''
    secondColumn.value = params.left_columns?.[1] ?? params.columns?.[1] ?? params.aggregations?.[0]?.column ?? ''
    secondary.value = params.right_source_id ?? params.source_ids?.[0] ?? secondarySources[0]?.source_id ?? ''
    updateRightColumns()
    rightColumns.value = params.right_columns?.[0] ?? rightColumns.value
    rightColumns2.value = params.right_columns?.[1] ?? ''
    rightOutputColumn.value = params.columns?.[0] ?? rightOutputColumn.value
    joinType.value = params.how ?? 'left'
    castType.value = params.target_type ?? 'string'
    filterOperator.value = params.conditions?.[0]?.operator ?? 'eq'
    appendMode.value = params.mode ?? 'by_name'
    confirmPosition.checked = params.confirm_by_position === true
    groupFunction.value = params.aggregations?.[0]?.function ?? 'sum'
    datePart.value = params.part ?? 'month'
    stepName.value = editingStep.name ?? ''
  }
  controls.append(field('Clave secundaria', rightColumns, 'consolidation-config-field'))
  controls.append(field('Segunda clave secundaria', rightColumns2, 'consolidation-config-field'))
  controls.append(field('Columna secundaria de salida', rightOutputColumn, 'consolidation-config-field'))
  controls.append(field('Tipo de combinación', joinType, 'consolidation-config-field'))
  controls.append(field('Modo de anexo', appendMode, 'consolidation-config-field'))
  controls.append(field('Confirmar anexo por posición', confirmPosition, 'consolidation-config-field'))
  const addButton = button(editingStep ? 'Actualizar paso' : 'Agregar paso', 'data-native-button', null, { type: 'submit', disabled: busy || !primary })
  const cancelButton = editingStep
    ? button('Cancelar edición', 'data-native-button data-native-button--outline', () => onEditStep(''), { disabled: busy })
    : null
  form.append(element('h3', '', editingStep ? 'Editar paso reproducible' : 'Nuevo paso reproducible'), field('Operación', type, 'consolidation-config-field'), field('Nombre del paso', stepName, 'consolidation-config-field'), controls, addButton)
  if (cancelButton) form.append(cancelButton)
  if (editingStep) {
    const params = editingStep.parameters ?? {}
    const inputValues = {
      value: params.conditions?.[0]?.value ?? params.value ?? params.decimals ?? '',
      new_name: params.new_name ?? params.new_columns?.join(',') ?? params.replacement ?? params.aggregations?.[0]?.name ?? '',
      expression: params.expression ?? '',
      delimiter: params.delimiter ?? params.separator ?? '',
    }
    for (const [name, value] of Object.entries(inputValues)) {
      const input = form.elements.namedItem(name)
      if (input) input.value = Array.isArray(value) ? value.join(',') : String(value)
    }
  }
  form.addEventListener('submit', (event) => {
    event.preventDefault()
    const operationType = selected(type)
    const columnName = selected(column)
    const parameters = {}
    if (['trim', 'lower', 'upper', 'filter', 'sort', 'select_columns', 'rename_column', 'drop_columns', 'duplicate_column', 'cast_column', 'replace_values', 'fill_null', 'round', 'split_column', 'date_part', 'group_by'].includes(operationType)) {
      parameters.column = columnName
    }
    if (operationType === 'filter') {
      parameters.conditions = [{ column: columnName, operator: selected(filterOperator), value: textControlValue(form, 'value') }]
    } else if (operationType === 'sort') {
      parameters.columns = [columnName]
      parameters.ascending = true
    } else if (operationType === 'select_columns') {
      parameters.columns = [columnName]
    } else if (operationType === 'rename_column' || operationType === 'duplicate_column') {
      parameters.new_name = textControlValue(form, 'new_name')
    } else if (operationType === 'cast_column') {
      parameters.target_type = selected(castType)
    } else if (operationType === 'replace_values') {
      parameters.value = textControlValue(form, 'value')
      parameters.replacement = textControlValue(form, 'new_name')
    } else if (operationType === 'fill_null') {
      parameters.value = textControlValue(form, 'value')
    } else if (operationType === 'drop_columns') {
      parameters.columns = [columnName]
      delete parameters.column
    } else if (operationType === 'round') {
      parameters.decimals = Number(textControlValue(form, 'value') || 0)
    } else if (operationType === 'split_column') {
      parameters.delimiter = textControlValue(form, 'delimiter')
      parameters.new_columns = textControlValue(form, 'new_name').split(',').map((name) => name.trim()).filter(Boolean)
    } else if (operationType === 'concat_columns') {
      parameters.columns = [columnName, selected(secondColumn)]
      parameters.new_name = textControlValue(form, 'new_name')
      parameters.separator = textControlValue(form, 'delimiter')
      delete parameters.column
    } else if (operationType === 'date_part') {
      parameters.part = selected(datePart)
      parameters.new_name = textControlValue(form, 'new_name')
    } else if (operationType === 'group_by') {
      parameters.columns = [columnName]
      parameters.aggregations = [{
        column: selected(secondColumn), function: selected(groupFunction), name: textControlValue(form, 'new_name'),
      }]
    } else if (operationType === 'calculated_column') {
      parameters.new_name = textControlValue(form, 'new_name')
      parameters.expression = textControlValue(form, 'expression')
    } else if (operationType === 'join') {
      const rightSourceId = selected(secondary)
      parameters.right_source_id = rightSourceId
      parameters.left_columns = [columnName, ...(selected(secondColumn) ? [selected(secondColumn)] : [])]
      parameters.right_columns = [selected(rightColumns), ...(selected(rightColumns2) ? [selected(rightColumns2)] : [])]
      parameters.how = selected(joinType)
      parameters.columns = [selected(rightOutputColumn)]
    } else if (operationType === 'append') {
      parameters.source_ids = [selected(secondary)]
      parameters.mode = selected(appendMode)
      parameters.confirm_by_position = confirmPosition.checked
    }
    const sourceIds = [...new Set([...(draft.source_ids ?? []), ...(parameters.right_source_id ? [parameters.right_source_id] : []), ...(parameters.source_ids ?? [])])]
    const operation = {
      step_id: editingStep?.step_id ?? globalThis.crypto?.randomUUID?.() ?? `step-${Date.now()}`,
      name: textControlValue(form, 'step_name').trim() || OPERATION_TYPES.find((item) => item.value === operationType)?.label || operationType,
      type: operationType,
      parameters,
      enabled: editingStep?.enabled ?? true,
    }
    const operations = [...(draft.operations ?? [])]
    const existingIndex = operations.findIndex((item) => item.step_id === editingStep?.step_id)
    if (existingIndex >= 0) operations[existingIndex] = operation
    else operations.push(operation)
    onDraftChange({ ...draft, source_ids: sourceIds, operations })
    if (editingStep) onEditStep('')
  })
  return form
}

function textControlValue(form, name) {
  return form.elements.namedItem(name)?.value ?? ''
}

export function renderDataTransformations({
  sources, pipelines, selectedPipelineId, pipelineDraft, editingStepId, preview, execution, busy,
  onSelectPipeline, onDraftChange, onEditStep, onCreate, onSave, onPreview, onExecute, onDelete, onCancelExecution,
}) {
  const section = element('section', 'consolidation-panel consolidation-transformations')
  section.append(element('h2', '', 'Transformación de Datos'))
  section.append(feedback('info', 'Los cambios se guardan como pasos declarativos. Las fuentes originales no se modifican; la vista previa es acotada y los datasets derivados generan dependencias versionadas automáticamente.'))
  if (!sources.length) {
    section.append(feedback('info', 'Agrega al menos una fuente antes de crear un pipeline.'))
    return section
  }
  const create = element('form', 'data-native-card consolidation-pipeline-create')
  const name = textInput({ name: 'pipeline_name', placeholder: 'Ej. Consolidación de inventario', required: true, maxLength: 120 })
  const source = selectInput('source_id', sourceOptions(sources), sources[0]?.source_id)
  const submitPipeline = (event) => {
    event.preventDefault()
    if (name.value.trim()) onCreate(name.value.trim(), selected(source))
  }
  create.append(
    field('Nombre del pipeline', name, 'consolidation-config-field'),
    field('Fuente inicial', source, 'consolidation-config-field'),
    button('Crear pipeline', 'data-native-button', null, { type: 'submit', disabled: busy }),
  )
  create.addEventListener('submit', submitPipeline)
  section.append(create)

  const workspace = element('div', 'consolidation-transform-workspace')
  const sourcePanel = element('aside', 'data-native-card consolidation-transform-source-panel')
  sourcePanel.append(element('h3', '', 'Fuentes y pipelines'))
  const sourceSearch = textInput({ name: 'source_search', placeholder: 'Buscar fuente…' })
  sourcePanel.append(field('Filtrar fuentes', sourceSearch, 'consolidation-config-field'))
  const sourceRows = []
  for (const item of sources) {
    const sourceRow = element('div', 'consolidation-transform-source')
    sourceRow.append(element('strong', '', item.logical_name), element('small', '', `${item.rows} filas · ${item.columns.length} columnas · ${item.source_kind === 'derived' ? 'dataset derivado' : 'fuente original'}`))
    if (item.derived_pipeline_id) {
      const producer = pipelines.find((pipeline) => pipeline.pipeline_id === item.derived_pipeline_id)
      sourceRow.append(element('small', '', `Resultado de: ${producer?.name ?? 'pipeline disponible'}`))
    }
    sourcePanel.append(sourceRow)
    sourceRows.push({ node: sourceRow, name: item.logical_name.toLocaleLowerCase() })
  }
  sourceSearch.addEventListener('input', () => {
    const query = sourceSearch.value.trim().toLocaleLowerCase()
    for (const item of sourceRows) item.node.hidden = query && !item.name.includes(query)
  })
  for (const pipeline of pipelines) {
    const selectButton = button(`${pipeline.name} · ${pipeline.status}`, `data-native-button data-native-button--outline${pipeline.pipeline_id === selectedPipelineId ? ' consolidation-pipeline-selected' : ''}`, () => onSelectPipeline(pipeline.pipeline_id), { disabled: busy })
    selectButton.classList.add('consolidation-pipeline-choice')
    sourcePanel.append(selectButton)
    if (pipeline.last_run_source_id) sourcePanel.append(element('small', 'consolidation-note', `Última ejecución: ${pipeline.last_run_rows} filas · ${pipeline.status}`))
    if (pipeline.depends_on?.length) {
      const names = pipeline.depends_on.map((id) => pipelines.find((item) => item.pipeline_id === id)?.name ?? id)
      sourcePanel.append(element('small', 'consolidation-note', `Depende de: ${names.join(', ')}`))
    }
  }
  workspace.append(sourcePanel)

  const editor = element('div', 'consolidation-transform-editor')
  if (!pipelineDraft) {
    editor.append(feedback('info', 'Selecciona un pipeline o crea uno nuevo.'))
  } else {
    const dependents = pipelines.filter((item) => item.pipeline_id !== pipelineDraft.pipeline_id && item.depends_on?.includes(pipelineDraft.pipeline_id))
    const dependencies = (pipelineDraft.depends_on ?? []).map((id) => pipelines.find((item) => item.pipeline_id === id)?.name ?? id)
    const executionActive = execution?.pipeline_id === pipelineDraft.pipeline_id && ['pending', 'running', 'cancellation_requested'].includes(execution.status)
    const heading = element('div', 'consolidation-section-heading')
    heading.append(element('h3', '', pipelineDraft.name), element('small', '', `Esquema v${pipelineDraft.schema_version ?? 1} · ${pipelineDraft.status ?? 'pendiente'}`))
    editor.append(heading)
    editor.append(element('p', 'consolidation-note', `Dependencias: ${dependencies.length ? dependencies.join(', ') : 'ninguna'} · Consumidores: ${dependents.length ? dependents.map((item) => item.name).join(', ') : 'ninguno'}`))
    const actions = element('div', 'consolidation-actions')
    actions.append(
      button('Guardar pipeline', 'data-native-button', onSave, { disabled: busy || executionActive }),
      button('Vista previa', 'data-native-button data-native-button--outline', () => onPreview(), { disabled: busy || executionActive }),
      button('Ejecutar y materializar', 'data-native-button', onExecute, { disabled: busy || executionActive }),
      button('Eliminar pipeline', 'data-native-button data-native-button--danger', onDelete, { disabled: busy || dependents.length > 0 }),
    )
    editor.append(actions)
    if (dependents.length) editor.append(feedback('warning', 'Este pipeline tiene consumidores. Elimina o cambia primero sus dependencias antes de eliminarlo.'))
    if (execution?.pipeline_id === pipelineDraft.pipeline_id) {
      const progressPanel = element('div', 'data-native-card consolidation-execution-panel')
      progressPanel.append(element('strong', '', `Ejecución ${execution.status}`))
      if (execution.steps_total > 0) {
        const progress = element('progress', 'consolidation-execution-progress')
        progress.max = execution.steps_total
        progress.value = execution.steps_completed
        progressPanel.append(progress)
        progressPanel.append(element('small', '', `${execution.steps_completed} de ${execution.steps_total} pasos · ${Number(execution.elapsed_seconds ?? 0).toFixed(1)} s`))
      } else {
        progressPanel.append(element('small', '', `Sin pasos declarativos · ${Number(execution.elapsed_seconds ?? 0).toFixed(1)} s`))
      }
      if (execution.current_step) progressPanel.append(element('small', '', `Actual: ${execution.current_step}`))
      if (['pending', 'running', 'cancellation_requested'].includes(execution.status)) {
        progressPanel.append(button(execution.status === 'cancellation_requested' ? 'Cancelación solicitada' : 'Cancelar ejecución', 'data-native-button data-native-button--outline', onCancelExecution, { disabled: execution.status === 'cancellation_requested' }))
      }
      if (execution.error?.message) progressPanel.append(feedback('error', execution.error.message))
      editor.append(progressPanel)
    }
    const steps = element('ol', 'consolidation-step-list')
    for (const [index, step] of (pipelineDraft.operations ?? []).entries()) {
      const item = element('li', 'consolidation-step')
      const title = element('div', 'consolidation-step-title')
      title.append(element('strong', '', step.name || step.type), element('small', '', step.type))
      const controls = element('div', 'consolidation-source-actions')
      controls.append(
        button('Editar', 'data-native-button data-native-button--outline', () => onEditStep?.(step.step_id), { disabled: busy }),
        button(step.enabled === false ? 'Activar' : 'Desactivar', 'data-native-button data-native-button--outline', () => {
          const operations = [...pipelineDraft.operations]
          operations[index] = { ...step, enabled: step.enabled === false }
          onDraftChange({ ...pipelineDraft, operations })
        }, { disabled: busy }),
        button('↑', 'data-native-button data-native-button--outline', () => {
          if (index === 0) return
          const operations = [...pipelineDraft.operations]
          ;[operations[index - 1], operations[index]] = [operations[index], operations[index - 1]]
          onDraftChange({ ...pipelineDraft, operations })
        }, { disabled: busy || index === 0 }),
        button('↓', 'data-native-button data-native-button--outline', () => {
          if (index >= pipelineDraft.operations.length - 1) return
          const operations = [...pipelineDraft.operations]
          ;[operations[index + 1], operations[index]] = [operations[index], operations[index + 1]]
          onDraftChange({ ...pipelineDraft, operations })
        }, { disabled: busy || index >= pipelineDraft.operations.length - 1 }),
        button('Quitar', 'data-native-button data-native-button--danger', () => {
          onDraftChange({ ...pipelineDraft, operations: pipelineDraft.operations.filter((_, itemIndex) => itemIndex !== index) })
        }, { disabled: busy }),
      )
      item.append(title, element('small', 'consolidation-step-parameters', JSON.stringify(step.parameters)), controls)
      if (step.enabled === false) item.classList.add('consolidation-step--disabled')
      steps.append(item)
    }
    editor.append(element('h3', '', 'Pasos aplicados'), steps)
    const editingStep = pipelineDraft.operations?.find((step) => step.step_id === editingStepId) ?? null
    editor.append(buildOperationForm(sources, pipelineDraft, editingStep, onDraftChange, onEditStep ?? (() => {}), busy))
  }
  workspace.append(editor)
  section.append(workspace)
  if (preview) {
    section.append(element('h3', 'consolidation-preview-title', 'Vista previa calculada'))
    section.append(element('p', 'consolidation-note', `${preview.rows} filas · ${preview.columns.length} columnas · página ${preview.offset + 1}–${preview.offset + preview.records.length}`))
    const search = textInput({ name: 'preview_search', placeholder: 'Buscar en esta página…' })
    const table = dataTable(preview.columns, preview.records, { wrapperClassName: 'native-table-wrap consolidation-preview-table' })
    search.addEventListener('input', () => {
      const query = search.value.trim().toLocaleLowerCase()
      const records = query
        ? preview.records.filter((row) => Object.values(row).some((value) => String(value ?? '').toLocaleLowerCase().includes(query)))
        : preview.records
      table.replaceWith(dataTable(preview.columns, records, { wrapperClassName: 'native-table-wrap consolidation-preview-table' }))
    })
    section.append(field('Buscar en la página actual', search, 'consolidation-quality-source'), table)
    const pagination = element('div', 'consolidation-actions')
    pagination.append(
      button('Anterior', 'data-native-button data-native-button--outline', () => onPreview(Math.max(0, preview.offset - preview.limit)), { disabled: busy || preview.offset <= 0 }),
      button('Siguiente', 'data-native-button data-native-button--outline', () => onPreview(preview.offset + preview.limit), { disabled: busy || !preview.truncated }),
    )
    section.append(pagination)
  }
  return section
}

export function renderDataQuality({ sources, rules, sourceId, report, busy, onSourceChange, onSaveRules, onRun }) {
  const section = element('section', 'consolidation-panel consolidation-quality')
  section.append(element('h2', '', 'Calidad de Datos'))
  section.append(feedback('info', 'El análisis recorre la fuente seleccionada completa; los ejemplos de incumplimiento se limitan a una página. Exactitud respecto a la realidad requiere datos de referencia autorizados.'))
  if (!sources.length) {
    section.append(feedback('info', 'Agrega al menos una fuente para ejecutar diagnósticos de calidad.'))
    return section
  }
  const source = selectInput('quality_source', sourceOptions(sources), sourceId || sources[0].source_id)
  source.addEventListener('change', () => onSourceChange(selected(source)))
  section.append(field('Fuente analizada', source, 'consolidation-quality-source'))

  const currentRules = rules.filter((rule) => rule.source_id === selected(source))
  const ruleEditor = element('form', 'data-native-card consolidation-quality-rule-form')
  const ruleName = textInput({ name: 'rule_name', placeholder: 'Ej. Código de artículo obligatorio', required: true, maxLength: 120 })
  const type = selectInput('rule_type', QUALITY_TYPES, 'required')
  const sourceInfo = sources.find((item) => item.source_id === selected(source))
  const column = selectInput('rule_column', (sourceInfo?.columns ?? []).map((name) => ({ value: name, label: name })), sourceInfo?.columns[0])
  const secondColumn = selectInput('second_column', (sourceInfo?.columns ?? []).map((name) => ({ value: name, label: name })), sourceInfo?.columns[1])
  const targetSources = sources.filter((item) => item.source_id !== selected(source))
  const targetSource = selectInput('target_source', sourceOptions(targetSources), targetSources[0]?.source_id)
  const targetColumn = selectInput('target_column', [], '')
  const updateTargetColumns = () => {
    const target = sources.find((item) => item.source_id === selected(targetSource))
    targetColumn.replaceChildren(...(target?.columns ?? []).map((name) => {
      const option = element('option', '', name)
      option.value = name
      return option
    }))
    targetColumn.value = target?.columns?.[0] ?? ''
  }
  targetSource.addEventListener('change', updateTargetColumns)
  updateTargetColumns()
  const compareOperator = selectInput('compare_operator', [
    { value: 'eq', label: 'igual a' }, { value: 'ne', label: 'distinto de' },
    { value: 'gt', label: 'mayor que' }, { value: 'gte', label: 'mayor o igual' },
    { value: 'lt', label: 'menor que' }, { value: 'lte', label: 'menor o igual' },
  ], 'eq')
  const minimum = textInput({ name: 'minimum', type: 'number', placeholder: 'Mínimo' })
  const maximum = textInput({ name: 'maximum', type: 'number', placeholder: 'Máximo' })
  const valueList = textInput({ name: 'values', placeholder: 'Valores separados por coma' })
  const pattern = textInput({ name: 'pattern', placeholder: 'Ej. [A-Z]{3}[0-9]{4}' })
  const dateFormat = textInput({ name: 'format', placeholder: 'Formato de fecha (opcional)' })
  const dayFirst = textInput({ name: 'day_first', type: 'checkbox' })
  const severity = selectInput('severity', [
    { value: 'info', label: 'Informativa' }, { value: 'warning', label: 'Advertencia' }, { value: 'blocking', label: 'Bloqueante' },
  ], 'warning')
  ruleEditor.append(
    element('h3', '', 'Nueva regla empresarial'),
    field('Nombre', ruleName, 'consolidation-config-field'),
    field('Tipo de regla', type, 'consolidation-config-field'),
    field('Columna', column, 'consolidation-config-field'),
    field('Segunda columna (comparación)', secondColumn, 'consolidation-config-field'),
    field('Fuente relacionada', targetSource, 'consolidation-config-field'),
    field('Columna relacionada', targetColumn, 'consolidation-config-field'),
    field('Comparación', compareOperator, 'consolidation-config-field'),
    field('Límite mínimo', minimum, 'consolidation-config-field'),
    field('Límite máximo', maximum, 'consolidation-config-field'),
    field('Valores permitidos', valueList, 'consolidation-config-field'),
    field('Patrón de formato', pattern, 'consolidation-config-field'),
    field('Formato de fecha', dateFormat, 'consolidation-config-field'),
    field('Día antes que mes', dayFirst, 'consolidation-config-field'),
    field('Severidad', severity, 'consolidation-config-field'),
    button('Agregar regla', 'data-native-button data-native-button--outline', null, { type: 'submit', disabled: busy }),
  )
  ruleEditor.addEventListener('submit', (event) => {
    event.preventDefault()
    const ruleType = selected(type)
    const rule = {
      rule_id: globalThis.crypto?.randomUUID?.() ?? `rule-${Date.now()}`,
      name: ruleName.value.trim(), description: '', source_id: selected(source),
      type: ruleType, columns: [selected(column)], severity: selected(severity), active: true,
    }
    if (ruleType === 'compare_columns') {
      rule.columns.push(selected(secondColumn))
      rule.operator = selected(compareOperator)
    }
    if (ruleType === 'exists_in_table') {
      rule.target_source_id = selected(targetSource)
      rule.target_column = selected(targetColumn)
    }
    if (ruleType === 'range' || ruleType === 'length') {
      if (minimum.value !== '') rule.minimum = Number(minimum.value)
      if (maximum.value !== '') rule.maximum = Number(maximum.value)
    }
    if (ruleType === 'allowed_values') rule.values = valueList.value.split(',').map((value) => value.trim()).filter(Boolean)
    if (ruleType === 'regex') rule.pattern = pattern.value
    if (ruleType === 'date_valid') {
      if (dateFormat.value) rule.format = dateFormat.value
      rule.day_first = dayFirst.checked
    }
    onSaveRules([...rules.filter((item) => item.source_id !== rule.source_id), ...rules.filter((item) => item.source_id === rule.source_id), rule])
  })
  section.append(ruleEditor)

  const ruleList = element('div', 'consolidation-quality-rule-list')
  ruleList.append(element('h3', '', 'Reglas configuradas'))
  for (const rule of currentRules) {
    const row = element('div', 'consolidation-quality-rule')
    row.append(element('strong', '', rule.name), element('small', '', `${rule.type} · ${rule.severity}`))
    const actions = element('div', 'consolidation-source-actions')
    actions.append(
      button(rule.active ? 'Desactivar' : 'Activar', 'data-native-button data-native-button--outline', () => {
        onSaveRules(rules.map((item) => item.rule_id === rule.rule_id ? { ...item, active: !item.active } : item))
      }, { disabled: busy }),
      button('Eliminar', 'data-native-button data-native-button--danger', () => {
        onSaveRules(rules.filter((item) => item.rule_id !== rule.rule_id))
      }, { disabled: busy }),
    )
    row.append(actions)
    ruleList.append(row)
  }
  section.append(ruleList, button('Ejecutar diagnóstico completo', 'data-native-button', () => onRun(), { disabled: busy }))
  if (report) {
    const metrics = element('div', 'consolidation-metrics')
    for (const [label, value] of [
      ['Filas', report.rows], ['Columnas', report.columns_count], ['Valores nulos', report.null_values],
      ['Registros duplicados', report.duplicate_rows], ['Reglas aprobadas', report.rules_passed], ['Reglas incumplidas', report.rules_failed],
    ]) {
      const card = element('article', 'consolidation-metric')
      card.append(element('span', '', label), element('strong', '', value))
      metrics.append(card)
    }
    section.append(metrics)
    if (report.columns?.length) section.append(dataTable(['name', 'dtype', 'null_count', 'distinct_count', 'completeness_percent'], report.columns))
    for (const result of report.rules ?? []) {
      const card = element('article', 'data-native-card consolidation-quality-result')
      card.append(element('strong', '', `${result.name}: ${result.passed ? 'aprobada' : `${result.failed_rows} registros afectados`}`))
      if (!result.passed && result.examples.length) {
        const columns = Object.keys(result.examples[0])
        card.append(dataTable(columns, result.examples))
      }
      section.append(card)
    }
    const nextResult = (report.rules ?? []).find((result) => !result.passed && result.failed_rows > result.offset + result.limit)
    const previousResult = (report.rules ?? []).find((result) => !result.passed && result.offset > 0)
    if (nextResult || previousResult) {
      const samplePages = element('div', 'consolidation-actions')
      samplePages.append(
        button('Ejemplos anteriores', 'data-native-button data-native-button--outline', () => onRun(Math.max(0, (previousResult?.offset ?? 0) - (previousResult?.limit ?? 50))), { disabled: busy || !previousResult }),
        button('Más ejemplos', 'data-native-button data-native-button--outline', () => onRun((nextResult?.offset ?? 0) + (nextResult?.limit ?? 50)), { disabled: busy || !nextResult }),
      )
      section.append(samplePages)
    }
    for (const note of report.limitations ?? []) section.append(element('small', 'consolidation-note', note))
  }
  return section
}