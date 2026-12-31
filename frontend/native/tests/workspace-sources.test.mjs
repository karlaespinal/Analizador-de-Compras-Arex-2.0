import assert from 'node:assert/strict'
import test from 'node:test'

const values = new Map()
globalThis.window = {
  sessionStorage: {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: key => values.delete(key),
  },
  addEventListener: () => {},
  dispatchEvent: () => true,
}
globalThis.CustomEvent ??= class extends Event {
  constructor(type, options = {}) {
    super(type)
    this.detail = options.detail
  }
}
globalThis.AREX_CONFIG = { apiBaseUrl: 'http://arex.test' }

const activeCompany = await import('../js/services/active-company.js')
const activeDataset = await import('../js/services/active-dataset.js')
const workspaceSources = await import('../js/services/workspace-sources.js')

test('a late source restoration does not replace a source selected while it was pending', async () => {
  activeDataset.setDatasetOwner('workspace-sources-test-user')
  activeCompany.setActiveCompanyId('workspace-sources-test-company')
  activeDataset.setActiveDataset({ dataset_id: 'source-before', company_id: 'workspace-sources-test-company' })

  let resolveResponse
  globalThis.fetch = () => new Promise(resolve => { resolveResponse = resolve })
  const restoring = workspaceSources.restoreActiveWorkspaceSource('test-token', 'shared')

  activeDataset.setActiveDataset({ dataset_id: 'source-selected', company_id: 'workspace-sources-test-company' })
  resolveResponse(new Response(JSON.stringify({
    active: true,
    dataset_id: 'source-restored',
    company_id: 'workspace-sources-test-company',
  }), { headers: { 'content-type': 'application/json' } }))

  assert.equal(await restoring, null)
  assert.equal(activeDataset.getActiveDataset()?.dataset_id, 'source-selected')
})