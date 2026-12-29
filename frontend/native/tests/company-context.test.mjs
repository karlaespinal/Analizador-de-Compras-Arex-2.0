import assert from 'node:assert/strict'
import test from 'node:test'

const values = new Map()
const listeners = new Map()
globalThis.window = {
  sessionStorage: {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
  },
  addEventListener: (type, callback) => {
    const callbacks = listeners.get(type) ?? new Set()
    callbacks.add(callback)
    listeners.set(type, callbacks)
  },
  dispatchEvent: (event) => {
    for (const callback of listeners.get(event.type) ?? []) callback(event)
    return true
  },
}
globalThis.CustomEvent ??= class extends Event {
  constructor(type, options = {}) {
    super(type)
    this.detail = options.detail
  }
}
globalThis.AREX_CONFIG = { apiBaseUrl: 'http://arex.test' }

const activeCompany = await import('../js/services/active-company.js')
const contextService = await import('../js/services/company-context.js?company-context-test')

test('active company selection is authorized, user-scoped, and ignores stale context responses', async () => {
  const firstCompany = { id: 'company-a', nombre: 'RepuestosFinder', role_code: 'admin_empresa', active: true }
  const secondCompany = { id: 'company-b', nombre: 'AREX Test', role_code: 'analista', active: true }
  let payload = { companies: [firstCompany], global_role: null }
  globalThis.fetch = async () => new Response(JSON.stringify(payload), {
    status: 200,
    headers: { 'content-type': 'application/json' },
  })

  await contextService.loadCompanyContext('user-one', 'token-one')
  assert.equal(activeCompany.getActiveCompanyId(), firstCompany.id)
  assert.equal(contextService.setActiveCompany, undefined)
  payload = { companies: [firstCompany, secondCompany] }
  const invalid = await contextService.loadCompanyContext('user-one', 'token-one', { force: true })
  assert.equal(invalid.loaded, false)
  assert.equal(activeCompany.getActiveCompanyId(), null)
  assert.equal(contextService.getActiveCompany(), null)
  payload = { companies: [firstCompany] }
  await contextService.loadCompanyContext('user-one', 'token-one', { force: true })

  payload = { companies: [{ id: 'company-c', nombre: 'Tercera empresa', role_code: 'admin_empresa', active: true }] }
  await contextService.loadCompanyContext('user-two', 'token-two')
  assert.equal(activeCompany.getActiveCompanyId(), 'company-c')
  activeCompany.setCompanyOwner('user-one')
  assert.equal(activeCompany.getActiveCompanyId(), firstCompany.id)
  activeCompany.setCompanyOwner('user-two')
  assert.equal(activeCompany.getActiveCompanyId(), 'company-c')

  let resolveStale
  globalThis.fetch = async (_url, options) => {
    if (options.headers.get('authorization') === 'Bearer token-stale') {
      return new Promise((resolve) => { resolveStale = resolve })
    }
    return new Response(JSON.stringify({
      companies: [{ id: 'company-current', nombre: 'Contexto actual', role_code: 'analista', active: true }],
    }), { status: 200, headers: { 'content-type': 'application/json' } })
  }
  const staleRequest = contextService.loadCompanyContext('user-stale', 'token-stale')
  await contextService.loadCompanyContext('user-current', 'token-current')
  resolveStale(new Response(JSON.stringify({
    companies: [{ id: 'company-stale', nombre: 'Contexto anterior', role_code: 'admin_empresa', active: true }],
  }), { status: 200, headers: { 'content-type': 'application/json' } }))
  await staleRequest

  const finalContext = contextService.getCompanyContext()
  assert.equal(finalContext.userId, 'user-current')
  assert.equal(finalContext.companies[0].id, 'company-current')
  assert.equal(activeCompany.getActiveCompanyId(), 'company-current')
})