import test from 'node:test'
import assert from 'node:assert/strict'

import { renderModelRegistry } from '../js/modules/consolidation-model-registry.js'
import { getActiveDataset, setActiveDataset, setDatasetOwner } from '../js/services/active-dataset.js'

class TestElement {
  constructor(tagName) {
    this.tagName = tagName
    this.children = []
    this.listeners = {}
    this.attributes = {}
    this.className = ''
    this.textContent = ''
    this.value = ''
    this.classList = { add: (value) => { this.className = `${this.className} ${value}`.trim() } }
  }

  append(...children) { this.children.push(...children) }
  addEventListener(name, callback) { this.listeners[name] = callback }
  setAttribute(name, value) { this.attributes[name] = value }
}

function allNodes(node) {
  return [node, ...(node.children ?? []).flatMap((child) => allNodes(child))]
}

function createView(overrides = {}) {
  const model = {
    model_id: 'model-1', name: 'Modelo comercial', description: 'Ventas y productos', category: 'ventas',
    status: 'published', current_version: 2, revision: 4, version_count: 2, updated_at: '2026-12-21T00:00:00Z',
    versions: [],
  }
  return renderModelRegistry({
    project: { project_id: 'project-1', name: 'Proyecto', version: 3, storage_mode: 'persistent' },
    items: [model], total: 1, offset: 0, limit: 25, selected: model, versions: [],
    onSearch() {}, onPage() {}, onSelect() {}, onCreate() {}, onVersion() {},
    onValidate() {}, onPublish() {}, onArchive() {}, ...overrides,
  })
}

test('Model Registry muestra catálogo y abre el detalle al seleccionar una fila', () => {
  const previousDocument = globalThis.document
  globalThis.document = { createElement: (tagName) => new TestElement(tagName) }
  try {
    let selectedId = ''
    const view = createView({ onSelect: (model) => { selectedId = model.model_id } })
    const nodes = allNodes(view)
    const tableRow = nodes.find((node) => node.className.includes('native-data-table-row--interactive'))

    assert.ok(nodes.some((node) => node.textContent === 'Modelos Guardados'))
    assert.ok(nodes.some((node) => node.textContent === 'Catálogo empresarial'))
    assert.equal(typeof tableRow.listeners.click, 'function')
    tableRow.listeners.click()
    assert.equal(selectedId, 'model-1')
  } finally {
    if (previousDocument === undefined) delete globalThis.document
    else globalThis.document = previousDocument
  }
})

test('La selección activa de Datos Lineal conserva procedencia de modelo y versión', () => {
  const previousWindow = globalThis.window
  const store = new Map()
  globalThis.window = { sessionStorage: {
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, value) => store.set(key, value),
    removeItem: (key) => store.delete(key),
  }, dispatchEvent: () => true }
  try {
    setDatasetOwner('model-registry-test-user')
    const selected = setActiveDataset({
      dataset_id: 'derived-session-1', filename: 'Modelo v2 · Productos',
      provenance: { model_id: 'model-1', model_version: 2, source_id: 'source-1' },
    })

    assert.equal(selected.provenance.model_id, 'model-1')
    assert.equal(getActiveDataset().provenance.model_version, 2)
  } finally {
    if (previousWindow === undefined) delete globalThis.window
    else globalThis.window = previousWindow
  }
})