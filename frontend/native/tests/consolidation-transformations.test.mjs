import assert from 'node:assert/strict'
import test from 'node:test'

import { renderDataQuality, renderDataTransformations } from '../js/modules/consolidation-transformations.js'

class TestElement {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase()
    this.children = []
    this.listeners = new Map()
    this.className = ''
    this.textContent = ''
    this.value = ''
    this.name = ''
    this.type = ''
    this.checked = false
    this.disabled = false
    this.hidden = false
    this.parentNode = null
    this.attributes = {}
    this.classList = {
      add: (...names) => { this.className = [...new Set([...this.className.split(/\s+/).filter(Boolean), ...names])].join(' ') },
    }
  }

  append(...nodes) {
    for (const node of nodes) {
      node.parentNode = this
      this.children.push(node)
    }
  }

  replaceChildren(...nodes) {
    this.children = []
    this.append(...nodes)
  }

  addEventListener(name, callback) {
    const listeners = this.listeners.get(name) ?? []
    listeners.push(callback)
    this.listeners.set(name, listeners)
  }

  dispatch(name) {
    const event = { preventDefault() {}, target: this }
    for (const callback of this.listeners.get(name) ?? []) callback(event)
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value)
  }

  click() {
    if (!this.disabled) this.dispatch('click')
  }

  cloneNode() {
    const copy = new TestElement(this.tagName)
    copy.textContent = this.textContent
    copy.value = this.value
    copy.disabled = this.disabled
    return copy
  }

  get options() {
    return this.children.filter((child) => child.tagName === 'OPTION')
  }

  get elements() {
    return {
      namedItem: (name) => findByName(this, name),
    }
  }

  get innerText() {
    return [this.textContent, ...this.children.map((child) => child.innerText)].filter(Boolean).join(' ')
  }
}

function findByName(root, name) {
  if (root.name === name) return root
  for (const child of root.children) {
    const found = findByName(child, name)
    if (found) return found
  }
  return null
}

function findByClass(root, className) {
  if (root.className.split(/\s+/).includes(className)) return root
  for (const child of root.children) {
    const found = findByClass(child, className)
    if (found) return found
  }
  return null
}

function allByTag(root, tagName) {
  return [
    ...(root.tagName === tagName.toUpperCase() ? [root] : []),
    ...root.children.flatMap((child) => allByTag(child, tagName)),
  ]
}

globalThis.document = { createElement: (tagName) => new TestElement(tagName) }

test('el editor nativo construye un join compuesto como operación declarativa', () => {
  const sources = [
    { source_id: 'products', logical_name: 'Productos', rows: 2, columns: ['SKU', 'Store', 'Name'], source_kind: 'upload' },
    { source_id: 'stock', logical_name: 'Inventario', rows: 2, columns: ['Code', 'Warehouse', 'Qty'], source_kind: 'upload' },
  ]
  let draft
  const root = renderDataTransformations({
    sources,
    pipelines: [],
    selectedPipelineId: 'pipeline-1',
    pipelineDraft: { pipeline_id: 'pipeline-1', name: 'Modelo', source_ids: ['products'], operations: [] },
    preview: null,
    busy: false,
    onSelectPipeline() {},
    onDraftChange: (value) => { draft = value },
    onCreate() {}, onSave() {}, onPreview() {}, onExecute() {}, onDelete() {},
  })

  const form = findByClass(root, 'consolidation-operation-form')
  const control = (name) => findByName(form, name)
  control('operation_type').value = 'join'
  control('column').value = 'SKU'
  control('second_column').value = 'Store'
  control('secondary_source').value = 'stock'
  control('secondary_source').dispatch('change')
  control('right_column').value = 'Code'
  control('right_column_2').value = 'Warehouse'
  control('right_output_column').value = 'Qty'
  control('join_type').value = 'left'
  form.dispatch('submit')

  assert.equal(draft.operations[0].type, 'join')
  assert.deepEqual(draft.operations[0].parameters.left_columns, ['SKU', 'Store'])
  assert.deepEqual(draft.operations[0].parameters.right_columns, ['Code', 'Warehouse'])
  assert.deepEqual(draft.operations[0].parameters.columns, ['Qty'])
  assert.deepEqual(draft.source_ids, ['products', 'stock'])
})

test('el editor vuelve a abrir y actualizar parámetros de un paso existente', () => {
  const step = { step_id: 'step-1', name: 'Normalizar código', type: 'trim', parameters: { column: 'SKU' }, enabled: true }
  let draft
  const root = renderDataTransformations({
    sources: [{ source_id: 'products', logical_name: 'Productos', rows: 1, columns: ['SKU', 'Name'], source_kind: 'upload' }],
    pipelines: [], selectedPipelineId: 'p',
    pipelineDraft: { pipeline_id: 'p', name: 'Preparación', source_ids: ['products'], operations: [step] },
    editingStepId: step.step_id, preview: null, busy: false,
    onSelectPipeline() {}, onDraftChange: (value) => { draft = value }, onEditStep() {},
    onCreate() {}, onSave() {}, onPreview() {}, onExecute() {}, onDelete() {},
  })
  const form = findByClass(root, 'consolidation-operation-form')
  assert.equal(findByName(form, 'operation_type').value, 'trim')
  assert.equal(findByName(form, 'column').value, 'SKU')
  findByName(form, 'column').value = 'Name'
  findByName(form, 'step_name').value = 'Limpiar nombre'
  form.dispatch('submit')

  assert.equal(draft.operations.length, 1)
  assert.equal(draft.operations[0].step_id, 'step-1')
  assert.equal(draft.operations[0].parameters.column, 'Name')
  assert.equal(draft.operations[0].name, 'Limpiar nombre')
})

test('la pestaña de Calidad permite generar una regla de consistencia tipada', () => {
  const sources = [{ source_id: 'inventory', logical_name: 'Inventario', rows: 3, columns: ['Available', 'Stock'], source_kind: 'upload' }]
  let savedRules
  const root = renderDataQuality({
    sources, rules: [], sourceId: 'inventory', report: null, busy: false,
    onSourceChange() {}, onSaveRules: (rules) => { savedRules = rules }, onRun() {},
  })
  const form = findByClass(root, 'consolidation-quality-rule-form')
  const control = (name) => findByName(form, name)
  control('rule_name').value = 'Disponible no supera stock'
  control('rule_type').value = 'compare_columns'
  control('rule_column').value = 'Available'
  control('second_column').value = 'Stock'
  control('compare_operator').value = 'lte'
  form.dispatch('submit')

  assert.equal(savedRules[0].type, 'compare_columns')
  assert.deepEqual(savedRules[0].columns, ['Available', 'Stock'])
  assert.equal(savedRules[0].operator, 'lte')
})

test('pestañas muestran páginas limitadas y controles de estado de pipeline', () => {
  const root = renderDataTransformations({
    sources: [{ source_id: 'products', logical_name: 'Productos', rows: 51, columns: ['SKU'], source_kind: 'upload' }],
    pipelines: [{ pipeline_id: 'p', name: 'Preparación', status: 'pending', source_ids: ['products'], operations: [] }],
    selectedPipelineId: 'p',
    pipelineDraft: { pipeline_id: 'p', name: 'Preparación', source_ids: ['products'], operations: [] },
    preview: { rows: 51, columns: ['SKU'], records: [{ SKU: '0001' }], offset: 0, limit: 1, truncated: true },
    busy: false,
    onSelectPipeline() {}, onDraftChange() {}, onCreate() {}, onSave() {}, onPreview() {}, onExecute() {}, onDelete() {},
  })

  assert.match(root.innerText, /Transformación de Datos/)
  assert.match(root.innerText, /Ejecutar y materializar/)
  assert.match(root.innerText, /Siguiente/)
  assert.equal(allByTag(root, 'table').length, 1)
})

test('el editor muestra dependencias, progreso real y permite solicitar cancelación', () => {
  let cancelled = false
  const root = renderDataTransformations({
    sources: [{ source_id: 'derived', logical_name: 'Salida', rows: 4, columns: ['SKU'], source_kind: 'derived', derived_pipeline_id: 'upstream' }],
    pipelines: [
      { pipeline_id: 'upstream', name: 'Origen', status: 'completed', source_ids: [], depends_on: [], operations: [] },
      { pipeline_id: 'consumer', name: 'Consumidor', status: 'running', source_ids: ['derived'], depends_on: ['upstream'], operations: [] },
      { pipeline_id: 'report', name: 'Informe', status: 'pending', source_ids: [], depends_on: ['consumer'], operations: [] },
    ],
    selectedPipelineId: 'consumer',
    pipelineDraft: { pipeline_id: 'consumer', name: 'Consumidor', status: 'running', source_ids: ['derived'], depends_on: ['upstream'], operations: [] },
    execution: { execution_id: 'exec-1', pipeline_id: 'consumer', status: 'running', steps_completed: 1, steps_total: 3, elapsed_seconds: 1.4, current_step: 'Normalizar SKU' },
    preview: null,
    busy: false,
    onSelectPipeline() {}, onDraftChange() {}, onCreate() {}, onSave() {}, onPreview() {}, onExecute() {}, onDelete() {},
    onCancelExecution: () => { cancelled = true },
  })

  assert.match(root.innerText, /Depende de: Origen/)
  assert.match(root.innerText, /Consumidores: Informe/)
  assert.match(root.innerText, /1 de 3 pasos/)
  assert.match(root.innerText, /Normalizar SKU/)
  const remove = allByTag(root, 'button').find((item) => item.textContent === 'Eliminar pipeline')
  assert.equal(remove.disabled, true)
  const cancel = allByTag(root, 'button').find((item) => item.textContent === 'Cancelar ejecución')
  cancel.click()
  assert.equal(cancelled, true)
})

test('el botón de alta de pipeline ejecuta la misma acción declarativa del formulario', () => {
  let created = null
  const root = renderDataTransformations({
    sources: [{ source_id: 'products', logical_name: 'Productos', rows: 2, columns: ['SKU'], source_kind: 'upload' }],
    pipelines: [], selectedPipelineId: '', pipelineDraft: null, editingStepId: '', preview: null,
    execution: null, busy: false,
    onSelectPipeline() {}, onDraftChange() {}, onEditStep() {},
    onCreate: (name, sourceId) => { created = { name, sourceId } },
    onSave() {}, onPreview() {}, onExecute() {}, onDelete() {}, onCancelExecution() {},
  })
  const form = findByClass(root, 'consolidation-pipeline-create')
  findByName(form, 'pipeline_name').value = 'Pipeline UI'
  form.dispatch('submit')

  assert.deepEqual(created, { name: 'Pipeline UI', sourceId: 'products' })
})

test('el botón de vista previa no pasa el evento DOM como offset de paginación', () => {
  let receivedOffset = null
  const root = renderDataTransformations({
    sources: [{ source_id: 'products', logical_name: 'Productos', rows: 2, columns: ['SKU'], source_kind: 'upload' }],
    pipelines: [{ pipeline_id: 'pipeline-1', name: 'Productos', status: 'pending', source_ids: ['products'], depends_on: [], operations: [] }],
    selectedPipelineId: 'pipeline-1',
    pipelineDraft: { pipeline_id: 'pipeline-1', name: 'Productos', status: 'pending', source_ids: ['products'], depends_on: [], operations: [] },
    editingStepId: '', preview: null, execution: null, busy: false,
    onSelectPipeline() {}, onDraftChange() {}, onEditStep() {}, onCreate() {}, onSave() {},
    onPreview: (offset = 0) => { receivedOffset = offset }, onExecute() {}, onDelete() {}, onCancelExecution() {},
  })

  allByTag(root, 'button').find((item) => item.textContent === 'Vista previa').click()

  assert.equal(receivedOffset, 0)
})

test('el botón de diagnóstico usa el offset predeterminado y no serializa el evento DOM', () => {
  let receivedOffset = null
  const root = renderDataQuality({
    sources: [{ source_id: 'inventory', logical_name: 'Inventario', rows: 3, columns: ['SKU'], source_kind: 'upload' }],
    rules: [], sourceId: 'inventory', report: null, busy: false,
    onSourceChange() {}, onSaveRules() {}, onRun: (offset = 0) => { receivedOffset = offset },
  })

  allByTag(root, 'button').find((item) => item.textContent === 'Ejecutar diagnóstico completo').click()

  assert.equal(receivedOffset, 0)
})

test('Calidad muestra paginación de ejemplos afectados', () => {
  const root = renderDataQuality({
    sources: [{ source_id: 'items', logical_name: 'Artículos', rows: 80, columns: ['SKU'], source_kind: 'upload' }],
    rules: [], sourceId: 'items', busy: false, onSourceChange() {}, onSaveRules() {}, onRun() {},
    report: {
      rows: 80, columns_count: 1, null_values: 0, duplicate_rows: 0,
      rules_passed: 0, rules_failed: 1, columns: [], limitations: [],
      rules: [{ rule_id: 'r', name: 'SKU obligatorio', passed: false, failed_rows: 80, offset: 0, limit: 50, examples: [{ _row_index: 0, SKU: null }] }],
    },
  })

  assert.match(root.innerText, /Más ejemplos/)
  assert.match(root.innerText, /Ejemplos anteriores/)
})