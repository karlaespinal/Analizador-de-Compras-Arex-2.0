import { disposeDataLineal, renderDataLineal } from './data-lineal.js'
import { disposeDataEditor, renderDataEditor } from './data-editor.js'
import { disposeIntegration, renderIntegration } from './integration.js'
import { disposeRelatedTables, renderRelatedTables } from './related-tables.js'
import { disposeDashboard, renderDashboard } from './dashboard.js'
import { disposeLive, renderLive } from './live.js'
import { disposeProjected, renderProjected } from './projected.js?v=20261214-xlsx-download'
import { disposeSellers, renderSellers } from './sellers.js'
import { disposeReports, renderReports } from './reports.js'
import { disposeConfigurations, renderConfigurations } from './configurations.js?v=20261217-arex-status-stability'
import { disposeConsolidation, renderConsolidation } from './consolidation.js?v=20261220-phase61-mdm'
import { disposeCompanies, renderCompanies } from './companies.js?v=20261229-isolated'

import { renderSpace, renderStorage } from './workspace.js'

const modules = new Map([
  ['mi-espacio', { render: renderSpace }],
  ['almacenamiento', { render: renderStorage }],
  ['datos-lineal', { render: renderDataLineal, dispose: disposeDataLineal }],
  ['consolidacion-datos', { render: renderConsolidation, dispose: disposeConsolidation }],
  ['edicion-datos', { render: renderDataEditor, dispose: disposeDataEditor }],
  ['integracion-datos', { render: renderIntegration, dispose: disposeIntegration }],
  ['tablas-relacionadas', { render: renderRelatedTables, dispose: disposeRelatedTables }],
  ['dashboard', { render: renderDashboard, dispose: disposeDashboard }],
  ['en-vivo', { render: renderLive, dispose: disposeLive }],
  ['proyectado', { render: renderProjected, dispose: disposeProjected }],
  ['vendedores', { render: renderSellers, dispose: disposeSellers }],
  ['reportes', { render: renderReports, dispose: disposeReports }],
  ['configuraciones', { render: renderConfigurations, dispose: disposeConfigurations }],
  ['usuarios', { render: renderCompanies, dispose: disposeCompanies }],
])

export function renderNativeModule(route, container, context) {
  const module = modules.get(route)
  if (!module) return false
  module.render(container, context)
  return true
}

export function disposeNativeModule(route) {
  modules.get(route)?.dispose?.()
}
