import assert from 'node:assert/strict'
import test from 'node:test'

import { createMdmDraft, renderMdmWorkspace } from '../js/modules/consolidation-mdm.js'

class TestElement {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase()
    this.children = []
    this.listeners = new Map()
    this.attributes = {}
    this.className = ''
    this.textContent = ''
    this.value = ''
    this.checked = false
    this.disabled = false
    this.options = []
  }
  append(...nodes) {
    for (const node of nodes) {
      node.parentNode = this
      this.children.push(node)
      if (this.tagName === 'SELECT' && node.tagName === 'OPTION') this.options.push(node)
    }
  }
  addEventListener(name, callback) {
    const listeners = this.listeners.get(name) ?? []
    listeners.push(callback)
    this.listeners.set(name, listeners)
  }
  setAttribute(name, value) { this.attributes[name] = String(value) }
  click() { if (!this.disabled) for (const callback of this.listeners.get('click') ?? []) callback({ preventDefault() {} }) }
  dispatch(name) { for (const callback of this.listeners.get(name) ?? []) callback({ preventDefault() {} }) }
}

globalThis.document = { createElement: (tagName) => new TestElement(tagName) }

function walk(root) { return [root, ...root.children.flatMap(walk)] }
function findText(root, text) { return walk(root).find((node) => node.textContent === text) }

const sources = [{ source_id: 'products-a', logical_name: 'Productos A', rows: 5, columns: ['SKU', 'Description', 'Brand'] }]

function emptyCallbacks() {
  return {
    onSubtab() {}, onRun() {}, onCancel() {}, onDraftChange() {}, onSaveDomain() {}, onNewDomain() {}, onSelectDomain() {},
    onRunHistoryPage() {}, onSelectRun() {}, onSourceChange() {}, onAttributeChange() {}, onPreview() {}, onPreviewPage() {},
    onDecision() {}, onPage() {}, onGoldenPage() {}, onMemberPage() {}, onRelationPage() {}, onDictionaryPage() {}, onAuditPage() {}, onSelectMaster() {},
    onOverride() {}, onRemoveMember() {}, onSaveDictionary() {}, onPublish() {},
    onRemoveRelation() {}, onDeactivateDictionary() {},
  }
}

test('el borrador MDM propone campos compatibles y no mapea atributos ausentes a la primera columna', () => {
  const draft = createMdmDraft([{ ...sources[0], columns: ['SKU', 'Description', 'Brand'] }])
  assert.deepEqual(draft.source_mappings[0].record_key_columns, ['SKU'])
  assert.equal(draft.source_mappings[0].attributes.reference, 'SKU')
  assert.equal(draft.source_mappings[0].attributes.description, 'Description')
  assert.equal(draft.source_mappings[0].attributes.brand, 'Brand')

  const sparse = createMdmDraft([{ ...sources[0], columns: ['ITEM_KEY'] }])
  assert.deepEqual(sparse.source_mappings[0].attributes, { reference: 'ITEM_KEY' })
})

test('Datos Maestros muestra las secciones, no auto-fusiona y bloquea contradicciones críticas', () => {
  const draft = createMdmDraft(sources)
  const domain = {
    domain_id: 'domain-1', name: 'Productos', revision: 1, source_mappings: draft.source_mappings,
    attributes: draft.attributes,
  }
  const calls = []
  const candidate = {
    candidate_id: 'candidate-1', score: 0.94, status: 'blocked',
    left: { source_name: 'Productos A', record_key: 'row-a' },
    right: { source_name: 'Productos B', record_key: 'row-b' },
    evidence: [{ name: 'Referencia', left_value: 'AA-1', right_value: 'AA-2', score: 0, weight: 2 }],
    contradictions: [{ name: 'Referencia' }], missing_attributes: [],
  }
  const root = renderMdmWorkspace({
    project: { storage_mode: 'persistent' }, sources, domains: [domain], domain, draft,
    subtab: 'matches', run: { run_id: 'run-1', status: 'completed', metrics: { algorithm_version: 'arex-mdm-1' } },
    candidates: [candidate], candidateTotal: 1, candidateOffset: 0,
    goldenRecords: { total: 0, records: [] }, selectedMasterId: '', members: { total: 0, members: [] },
    relations: { total: 0, relations: [] }, dictionary: { total: 0, entries: [] },
    audit: { total: 0, events: [] }, preview: null, publication: null, busy: false,
    callbacks: { ...emptyCallbacks(), onDecision: (...args) => calls.push(args) },
  })
  for (const label of ['Resumen', 'Entidades', 'Normalización', 'Coincidencias', 'Registros maestros', 'Alias y equivalencias', 'Reglas', 'Auditoría']) {
    assert.ok(findText(root, label), `falta sección MDM: ${label}`)
  }
  assert.ok(findText(root, 'Bloqueado por contradicción crítica: Referencia.'))
  const duplicate = findText(root, 'Confirmar identidad')
  assert.equal(duplicate.disabled, true)
  duplicate.click()
  assert.deepEqual(calls, [])
})

test('el diccionario permite retirar una equivalencia sin borrar la entrada silenciosamente', () => {
  const draft = createMdmDraft(sources)
  const domain = { domain_id: 'domain-1', name: 'Productos', revision: 3,
    source_mappings: draft.source_mappings, attributes: draft.attributes }
  const removed = []
  const root = renderMdmWorkspace({
    project: { storage_mode: 'persistent' }, sources, domains: [domain], domain, draft,
    subtab: 'relations', run: null, candidates: [], candidateTotal: 0, candidateOffset: 0,
    goldenRecords: { total: 0, records: [] }, selectedMasterId: '', members: { total: 0, members: [] },
    relations: { total: 0, relations: [] },
    dictionary: { total: 1, entries: [{ entry_id: 'entry-1', attribute_id: 'brand', original_value: 'ACME Co.',
      normalized_value: 'ACME', equivalence_type: 'brand', evidence: 'Validación manual', revision: 1 }] },
    audit: { total: 0, events: [] }, preview: null, publication: null, busy: false,
    callbacks: { ...emptyCallbacks(), onDeactivateDictionary: (entryId) => removed.push(entryId) },
  })
  const action = findText(root, 'Desactivar ACME Co. → ACME')
  assert.ok(action)
  action.click()
  assert.deepEqual(removed, ['entry-1'])
})

test('el borrador expone límites de ejecución y estrategias de blocking configurables', () => {
  const draft = createMdmDraft(sources)
  assert.equal(draft.max_block_size, 200)
  assert.equal(draft.max_comparisons, 100000)
  assert.ok(draft.attributes.find((item) => item.attribute_id === 'reference').blocking_strategies.includes('ngrams'))
  assert.ok(draft.attributes.find((item) => item.attribute_id === 'description').blocking_strategies.includes('tokens'))
})

test('la vista muestra progreso medido y permite solicitar cancelación cooperativa', () => {
  const draft = createMdmDraft(sources)
  const domain = { domain_id: 'domain-1', name: 'Productos', revision: 1,
    source_mappings: draft.source_mappings, attributes: draft.attributes }
  const cancelled = []
  const root = renderMdmWorkspace({
    project: { storage_mode: 'persistent' }, sources, domains: [domain], domain, draft,
    subtab: 'summary', run: { run_id: 'run-active', status: 'running', stage: 'normalizing', progress: 0.4,
      processed_count: 40, total_count: 100, execution_state: { elapsed_seconds: 2.5, candidates_generated: 0 } },
    candidates: [], candidateTotal: 0, candidateOffset: 0,
    goldenRecords: { total: 0, records: [] }, selectedMasterId: '', members: { total: 0, members: [] },
    relations: { total: 0, relations: [] }, dictionary: { total: 0, entries: [] },
    audit: { total: 0, events: [] }, preview: null, publication: null, busy: false,
    callbacks: { ...emptyCallbacks(), onCancel: () => cancelled.push('run-active') },
  })
  const progress = walk(root).find((node) => node.tagName === 'PROGRESS')
  assert.equal(progress.value, 0.4)
  const cancel = findText(root, 'Cancelar ejecución')
  assert.ok(cancel)
  cancel.click()
  assert.deepEqual(cancelled, ['run-active'])
})

test('la vista identifica el refresh incremental y los candidatos conservados', () => {
  const draft = createMdmDraft(sources)
  const domain = { domain_id: 'domain-1', name: 'Productos', revision: 1,
    source_mappings: draft.source_mappings, attributes: draft.attributes }
  const props = {
    project: { storage_mode: 'persistent' }, sources, domains: [domain], domain, draft,
    run: { run_id: 'run-incremental', status: 'completed', metrics: {
      algorithm_version: 'arex-mdm-3', candidate_refresh: 'incremental_candidate_reuse',
      candidates_reused: 4, candidate_pairs_recalculated: 2, candidate_pairs_scored: 2,
      all_pairs_comparison_count: 10,
    } },
    candidates: [{ candidate_id: 'candidate-1', score: 0.8, status: 'pending', reused: true,
      left: { source_name: 'Productos A' }, right: { source_name: 'Productos B' }, evidence: [],
      contradictions: [], missing_attributes: [] }],
    candidateTotal: 1, candidateOffset: 0,
    goldenRecords: { total: 0, records: [] }, selectedMasterId: '', members: { total: 0, members: [] },
    relations: { total: 0, relations: [] }, dictionary: { total: 0, entries: [] },
    audit: { total: 0, events: [] }, preview: null, publication: null, busy: false,
    callbacks: emptyCallbacks(),
  }
  const overview = renderMdmWorkspace({ ...props, subtab: 'summary', runs: [], goldenRecords: { total: 0, records: [] } })
  assert.ok(findText(overview, 'Actualización incremental: 4 candidatos reutilizados y 2 pares recalculados.'))
  const review = renderMdmWorkspace({ ...props, subtab: 'matches' })
  assert.ok(findText(review, 'Candidato conservado de ejecución compatible'))
})
