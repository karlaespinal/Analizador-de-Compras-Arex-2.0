import { currentRoute, navigate } from '../core/router.js'
import { getActiveCompanyId } from './active-company.js'
import { getActiveDataset, getDashboardDataset, setActiveDataset, clearActiveAnalysis, setActiveAnalysis, getActiveAnalysis } from './active-dataset.js'

const routes = new Set(['dashboard', 'datos-lineal', 'tablas-relacionadas', 'en-vivo', 'proyectado',
  'vendedores', 'edicion-datos', 'integracion-datos', 'reportes', 'configuraciones'])
const tabs = new Set(['resumen', 'ventas', 'compras', 'inventario', 'proveedores', 'finanzas', 'vendedores'])
let mounted
let destination
let projection

export function rememberProjection(calculation, publication) {
  projection = calculation?.source_type === 'dataset' ? {
    calculation, publication, company: getActiveCompanyId(), expires: Date.now() + 14 * 60000,
  } : null
}

export function activeProjection() {
  if (projection && (projection.company !== getActiveCompanyId() || projection.expires <= Date.now()
    || projection.calculation.source_id !== getActiveDataset()?.dataset_id)) projection = null
  return projection
}

export function bindAgent(route, read, handlers = {}) {
  unbindAgent()
  const controller = new AbortController()
  mounted = { route, read, controller }
  for (const [event, handler] of Object.entries(handlers)) {
    window.addEventListener('arex:' + event, ({ detail }) => handler(detail), { signal: controller.signal })
  }
}

export function unbindAgent() {
  mounted?.controller.abort()
  mounted = null
}

export function agentScope() {
  const route = currentRoute()
  const { source, ...view } = mounted?.route === route ? mounted.read() : {}
  if (route === 'consolidacion-datos') return { dataset: null, view }
  const dataset = source === null && ['en-vivo', 'vendedores', 'proyectado'].includes(route) ? null
    : source ?? (route === 'dashboard' ? getDashboardDataset() : getActiveDataset())
  const saved = activeProjection()
  if (saved && !view.result_id && [saved.calculation.source_id, saved.publication].includes(dataset?.dataset_id)) {
    view.result_id = saved.calculation.result_id
    view.result_version = saved.calculation.version ?? 0
  }
  const permitted = !dataset?.company_id || dataset.company_id === getActiveCompanyId()
  return { dataset: permitted ? dataset : null, view: permitted ? view : {} }
}

export function emit(name, detail) {
  window.dispatchEvent(new CustomEvent('arex:' + name, { detail }))
}

export function updateViews(result) {
  if (result.transfer) {
    projection = null
    setActiveDataset(result)
    navigate('proyectado')
  } else if (result.dataset_id) {
    const active = getActiveDataset()
    if (active?.dataset_id === result.dataset_id) {
      projection = null
      setActiveDataset({ ...active, ...result, preview: result.preview ?? [] })
    }
    emit('dataset-updated', result)
  } else if (result.result_id) {
    if (projection?.calculation.result_id === result.result_id) {
      projection.calculation.version = result.version
      if (result.summary) projection.calculation.summary = result.summary
      projection.expires = Date.now() + 14 * 60000
    }
    if (result.publication && result.publication.dataset_id === getActiveAnalysis()?.dataset_id) {
      setActiveAnalysis({ ...result.publication, company_id: getActiveCompanyId() })
    } else if (result.publication_failed) clearActiveAnalysis()
    emit('projected-updated', result)
  } else if (result.integration_id) emit('integration-updated', result)
  if (!result.integration_id) emit('dashboard-invalidated', result)
  emit('action-completed', result)
}

export function requestView(ui) {
  if (ui?.type === 'projection') {
    if (currentRoute() !== 'proyectado' || agentScope().view.result_id !== ui.result_id
      || ['marca', 'familia', 'categoria_abc', 'search'].some(k => typeof (ui[k] ?? '') !== 'string' || (ui[k]?.length ?? 0) > 256)) return false
    if ((ui.order != null && (typeof ui.order !== 'string' || !ui.order.length || ui.order.length > 256))
      || ['only_purchase', 'descending'].some(k => ui[k] !== undefined && typeof ui[k] !== 'boolean')) return false
    emit('projection-filters', ui)
    emit('filters-changed', ui)
    return true
  }
  if (ui?.chart != null && (ui.route !== 'dashboard' || typeof ui.chart !== 'string'
    || !ui.chart || ui.chart.length > 256 || !ui.dataset_id)) return false
  if (ui?.version != null && (getDashboardDataset()?.version ?? 0) !== ui.version) return false
  if (ui?.type === 'forecast') {
    if (![1, 2, 3].includes(ui.horizon) || ![3, 6, 12].includes(ui.window)
      || !ui.result || ui.result.dataset_id !== ui.dataset_id || ui.result.horizon !== ui.horizon) return false
    if (getDashboardDataset()?.dataset_id !== ui.dataset_id || !['codigo', 'familia', 'marca'].includes(ui.level)
      || typeof ui.selection !== 'string' || !ui.selection.length || ui.selection.length > 256) return false
    destination = { tab: 'ventas', forecast: ui }
    navigate('dashboard')
    return true
  }
  if (ui?.type !== 'navigate' || !routes.has(ui.route) || (ui.tab && !tabs.has(ui.tab))) return false
  if (ui.filters !== undefined) {
    if (ui.route !== 'dashboard' || !ui.filters || Array.isArray(ui.filters) || typeof ui.filters !== 'object'
      || Object.entries(ui.filters).some(([key, value]) => key.length > 256 ||
        (Array.isArray(value) ? value.length > 10 || value.some(v => typeof v !== 'string' || v.length > 256)
          : typeof value !== 'string' || value.length > 256))) return false
    if (getDashboardDataset()?.dataset_id !== ui.dataset_id) return false
    emit('filters-changed', ui.filters)
  }
  destination = ui.route === 'dashboard' ? ui : null
  navigate(ui.route)
  return true
}

export function dashboardDestination() {
  const view = destination
  destination = null
  return view
}
