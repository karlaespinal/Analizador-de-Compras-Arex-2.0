import test from 'node:test'
import assert from 'node:assert/strict'

class FakeElement {
  constructor(tagName) {
    this.tagName = tagName
    this.children = []
    this.listeners = new Map()
    this.attributes = {}
    this.className = ''
    this.textContent = ''
    this.style = {}
    this.classList = { add: (value) => { this.className = `${this.className} ${value}`.trim() } }
  }

  append(...nodes) {
    for (const node of nodes) {
      this.children.push(node)
      node.parentNode = this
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

  removeEventListener(name, callback) {
    this.listeners.set(name, (this.listeners.get(name) ?? []).filter((item) => item !== callback))
  }

  setAttribute(name, value) { this.attributes[name] = String(value) }
  dispatch(name, event = {}) { for (const callback of this.listeners.get(name) ?? []) callback({ target: this, ...event }) }
  get options() { return this.children.filter((child) => child.tagName === 'option') }
  get selectedOptions() { return this.options.filter((item) => item.selected || item.value === this.value) }
  set value(value) {
    this._value = String(value ?? '')
    if (!this.multiple) for (const item of this.options) item.selected = item.value === this._value
  }
  get value() { return this._value ?? '' }
}

function flatten(node) {
  return [node, ...(node.children ?? []).flatMap((child) => flatten(child))]
}

const listeners = new Map()
const storage = new Map()
globalThis.window = {
  sessionStorage: {
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
    removeItem: (key) => storage.delete(key),
  },
  addEventListener: (name, callback) => {
    const entries = listeners.get(name) ?? []
    entries.push(callback)
    listeners.set(name, entries)
  },
  removeEventListener: (name, callback) => listeners.set(name, (listeners.get(name) ?? []).filter((item) => item !== callback)),
  dispatchEvent: (event) => { for (const callback of listeners.get(event.type) ?? []) callback(event) },
}
globalThis.document = {
  createElement: (tagName) => new FakeElement(tagName),
  createElementNS: (_namespace, tagName) => new FakeElement(tagName),
}
globalThis.location = { origin: 'http://127.0.0.1:8010' }

const { createDashboardIntelligence } = await import('../js/modules/dashboard-intelligence.js')

function jsonResponse(payload) {
  return new Response(JSON.stringify(payload), { status: 200, headers: { 'content-type': 'application/json' } })
}

function companyModel(companyId, modelId, name) {
  return {
    items: [{ model_id: modelId, name, category: 'ventas', status: 'published', current_version: 1 }],
    total: 1,
  }
}

function contextFor(companyId, modelId, name) {
  return {
    company_id: companyId,
    model: { model_id: modelId, name, category: 'ventas', version: 1, snapshot_sha256: 'a'.repeat(64), source_revision: 3 },
    publication: { status: 'published', current_version: 1, is_latest: true, published_at: '2026-12-21T00:00:00Z', validation: { blockers: [], warnings: [] } },
    sources: [], dimensions: [], hierarchies: [], measures: [], tables: [],
  }
}

test('el Dashboard obtiene modelos/versiones de API autenticada sin modificar el flujo Excel', async () => {
  const calls = []
  globalThis.fetch = async (url, options) => {
    calls.push({ url: String(url), options })
    const path = new URL(String(url), globalThis.location.origin).pathname
    if (path === '/api/v1/dashboard/models') return jsonResponse(companyModel('company-a', 'model-a', 'Ventas A'))
    if (path.endsWith('/versions')) return jsonResponse([{ version: 1, published_at: '2026-12-21T00:00:00Z' }])
    if (path.endsWith('/versions/1')) return jsonResponse(contextFor('company-a', 'model-a', 'Ventas A'))
    if (path === '/api/v1/dashboard/saved') return jsonResponse({ items: [], total: 0 })
    throw new Error(`Unexpected API request: ${path}`)
  }
  const host = new FakeElement('main')
  const dashboard = createDashboardIntelligence('session-token')
  dashboard.render(host)
  await new Promise((resolve) => setTimeout(resolve, 0))

  const text = flatten(host).map((node) => node.textContent).join(' ')
  assert.match(text, /Ventas A/)
  assert.match(text, /modelo publicado/i)
  assert.ok(calls.every((call) => call.options.credentials === 'omit'))
  assert.ok(calls.every((call) => call.options.headers.get('authorization') === 'Bearer session-token'))
  dashboard.dispose()
})

test('el cambio de empresa descarta una respuesta vieja y vuelve a cargar el catálogo', async () => {
  let resolveFirst
  let modelRequestCount = 0
  const calls = []
  globalThis.fetch = async (url, options) => {
    const parsed = new URL(String(url), globalThis.location.origin)
    calls.push({ path: parsed.pathname, company: options.headers.get('x-arex-company') })
    if (parsed.pathname === '/api/v1/dashboard/models') {
      modelRequestCount += 1
      if (modelRequestCount === 1) return new Promise((resolve) => { resolveFirst = resolve })
      return jsonResponse(companyModel('company-b', 'model-b', 'Ventas empresa B'))
    }
    if (parsed.pathname.endsWith('/versions')) return jsonResponse([{ version: 1, published_at: '2026-12-21T00:00:00Z' }])
    if (parsed.pathname.endsWith('/versions/1')) return jsonResponse(contextFor('company-b', 'model-b', 'Ventas empresa B'))
    if (parsed.pathname === '/api/v1/dashboard/saved') return jsonResponse({ items: [], total: 0 })
    throw new Error(`Unexpected API request: ${parsed.pathname}`)
  }
  const host = new FakeElement('main')
  const dashboard = createDashboardIntelligence('session-token')
  dashboard.render(host)
  await new Promise((resolve) => setTimeout(resolve, 0))
  storage.set('arex-active-company', 'company-b')
  window.dispatchEvent({ type: 'arex:active-company-changed', detail: { companyId: 'company-b' } })
  await new Promise((resolve) => setTimeout(resolve, 0))
  resolveFirst(jsonResponse(companyModel('company-a', 'model-a', 'Ventas empresa A')))
  await new Promise((resolve) => setTimeout(resolve, 0))

  const text = flatten(host).map((node) => node.textContent).join(' ')
  assert.match(text, /Ventas empresa B/)
  assert.doesNotMatch(text, /Ventas empresa A/)
  assert.ok(calls.some((call) => call.path === '/api/v1/dashboard/models' && call.company === 'company-b'))
  dashboard.dispose()
})