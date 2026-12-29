import { requestApi } from './api-client.js'
import { getActiveCompanyId, setActiveCompanyId, setCompanyOwner } from './active-company.js'

let state = { userId: '', loading: false, loaded: false, error: '', companies: [], globalRole: null }
let pending
let contextController
let generation = 0

function publish() {
  if (typeof window !== 'undefined') window.dispatchEvent(new Event('arex:company-context-updated'))
}

export function getCompanyContext() {
  return { ...state, companies: [...state.companies] }
}

export function resetCompanyContext() {
  if (!state.userId && !state.loading && !state.loaded) return
  contextController?.abort()
  contextController = undefined
  generation += 1
  pending = undefined
  state = { userId: '', loading: false, loaded: false, error: '', companies: [], globalRole: null }
  setCompanyOwner('')
  publish()
}

export function loadCompanyContext(userId, token, { force = false } = {}) {
  if (!userId || !token) return Promise.resolve(getCompanyContext())
  if (state.userId !== userId) {
    contextController?.abort()
    contextController = undefined
    generation += 1
    pending = undefined
    setCompanyOwner(userId)
    state = { userId, loading: false, loaded: false, error: '', companies: [], globalRole: null }
  }
  if (pending && state.userId === userId) return pending
  if (state.loaded && !force) return Promise.resolve(getCompanyContext())

  const requestGeneration = ++generation
  const controller = new AbortController()
  contextController = controller
  state = { ...state, loading: true, error: '' }
  pending = requestApi('/api/v1/companies/context', { token, companyId: null, signal: controller.signal })
    .then((result) => {
      if (requestGeneration !== generation || state.userId !== userId) return getCompanyContext()
      const companies = Array.isArray(result.companies) ? result.companies : []
      if (companies.length > 1 || companies.some(company => company.role_code === 'superadmin_arex')) {
        throw new Error('El contexto no corresponde a una única empresa autorizada.')
      }
      state = { ...state, loading: false, loaded: true, error: '', companies, globalRole: result.global_role ?? null }
      const selected = getActiveCompanyId()
      if (!companies.some((company) => company.id === selected)) {
        setActiveCompanyId(companies[0]?.id ?? null)
      }
      publish()
      return getCompanyContext()
    })
    .catch((error) => {
      if (requestGeneration !== generation || state.userId !== userId) return getCompanyContext()
      state = {
        ...state, companies: [], globalRole: null,
        loading: false,
        loaded: false,
        error: error instanceof Error ? error.message : 'No se pudo cargar el contexto empresarial.',
      }
      setActiveCompanyId(null)
      publish()
      return getCompanyContext()
    })
    .finally(() => {
      if (requestGeneration === generation) {
        pending = undefined
        contextController = undefined
      }
    })
  return pending
}

export function getActiveCompany() {
  const companyId = getActiveCompanyId()
  return state.companies.find((item) => item.id === companyId) ?? null
}