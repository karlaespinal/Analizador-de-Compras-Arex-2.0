import { button, element } from '../core/dom.js'
import { requestApi } from '../services/api-client.js'
import { salesOptions, salesPrompt } from './consolidation-sales.js'

import { publicationPanel } from './consolidation-publication.js'

const base = '/api/v1/arex/project-runs'
const outline = 'data-native-button data-native-button--outline'
const labels = {
  queued: 'En cola', running: 'En ejecución', waiting_key: 'Vuelve a configurar tu clave de voz y reanuda.',
  waiting_permission: 'Revisa los permisos antes de reanudar.', clarification: 'Revisa las fuentes y filtros en la vista previa.',
  cancelled: 'Cancelada', failed: 'Fallida', stale: 'La revisión cambió. Inicia un nuevo análisis.',
  completed: 'Completada', sources: 'Verificando fuentes', sales: 'Calculando y conciliando ventas',
  recovering: 'Recuperando el paso pendiente', sources_verified: 'Fuentes verificadas', retry: 'Esperando para reintentar',
  invalid_data: 'Revisa los datos en la vista previa.', unavailable: 'Fuentes no disponibles.',
  attempt_limit: 'Se alcanzó el límite de intentos.', internal_error: 'No se pudo verificar el cálculo.',
  model_ready: 'Modelo publicado y verificado', dashboard_ready: 'Tablero guardado',
  result_limit: 'El resultado supera el límite de esta vista.',
}

// Solo se conserva la selección en memoria. La recuperación siempre requiere otra consulta autorizada.
export function runPanel(current, ui, reference, renderPreview) {
  const box = element('section', 'arex-runs')
  box.hidden = true
  const project = reference()
  if (project?.storage_mode !== 'persistent') return box
  const endpoint = base + '?project_id=' + encodeURIComponent(project.project_id)
  const token = current.accessToken
  const companyId = current.companyId
  let generation = 0
  let timer
  let entries = []
  let ready = false
  let dashboards = false
  const start = button('Ejecutar en segundo plano', 'data-native-button', () => {
    const selected = reference()
    if (!selected?.source_ids.length || ui.goal.trim().toLowerCase() !== salesPrompt.toLowerCase()) return
    const payload = { project: selected, company_id: companyId, sales_options: salesOptions(ui) }
    const fingerprint = JSON.stringify(payload)
    if (ui.pendingRun?.fingerprint !== fingerprint) ui.pendingRun = { fingerprint, id: crypto.randomUUID() }
    void load('start', { ...payload, request_id: ui.pendingRun.id })
  })
  const history = element('div', 'consolidation-actions')
  const status = element('div')
  status.setAttribute('aria-live', 'polite')
  box.append(element('strong', '', 'Ejecuciones privadas · Indicadores de ventas'),
    element('small', '', 'Se guarda el resultado con el proyecto. Puedes cerrar este panel y volver a consultar la tarea.'),
    start, history, status)

  function sync() {
    start.hidden = ui.goal.trim().toLowerCase() !== salesPrompt.toLowerCase()
    start.disabled = !ready || !ui.ids.length || Boolean(ui.request || current.busy)
  }
  box.sync = sync
  function active() {
    return box.isConnected && current.assistantPreview === ui && current.accessToken === token &&
      reference()?.project_id === project.project_id
  }
  const api = (path, options = {}) => requestApi(path, { token, companyId, ...options })
  function show(task) {
    history.replaceChildren()
    for (const entry of entries) {
      const title = new Date(entry.created_at).toLocaleString('es-BO') + ' · ' +
        labels[entry.id === task?.id ? task.status : entry.status] + ' · ' + entry.id.slice(0, 8)
      history.append(button(title, outline, () => {
        ui.runId = entry.id
        void load('read')
      }, { disabled: entry.id === task?.id }))
    }
    status.replaceChildren()
    if (!task) return
    const controls = element('div', 'consolidation-actions')
    const info = element('p', '', labels[task.status] + ' · ' + task.step + ' de 2 pasos verificados · Revisión ' + task.revision)
    const events = element('ol')
    for (const event of task.events) {
      events.append(element('li', '', new Date(event.recorded_at).toLocaleTimeString('es-BO') + ' · ' +
        (labels[event.code] || 'Estado actualizado')))
    }
    if (task.can_resume) controls.append(button('Reanudar', outline, () => void load('resume')))
    if (task.can_cancel) controls.append(button('Cancelar ejecución', outline, () => void load('cancel')))
    status.append(info, events, controls)
    if (task.result && task.revision === project.revision) {
      status.append(element('p', '', task.result.summary), renderPreview(task.result))
      if (dashboards) status.append(publicationPanel(task, api, active))
    }
    if (['queued', 'running'].includes(task.status)) {
      timer = setTimeout(() => { if (active()) void load('read') }, 2500)
    }
  }

  async function load(action, body) {
    if (!active()) return
    clearTimeout(timer)
    const turn = ++generation
    const valid = () => turn === generation && active()
    ready = false
    sync()
    if (action !== 'read') status.replaceChildren()
    try {
      if (action === 'start') {
        const response = await api(base, { method: 'POST', body })
        if (!valid()) return
        ui.runId = response.id
        ui.pendingRun = null
      } else if (action === 'cancel' || action === 'resume') {
        await api(base + '/' + ui.runId + '/' + action, { method: 'POST' })
        if (!valid()) return
      }
      if (action !== 'read') {
        const response = await api(endpoint)
        if (!valid() || !response.enabled) return
        box.hidden = false
        entries = response.runs
        dashboards = response.dashboards === true
        if (!entries.some(r => r.id === ui.runId)) ui.runId = entries[0]?.id
      }
      const task = ui.runId ? await api(base + '/' + ui.runId) : null
      if (valid()) show(task)
    } catch {
      if (!valid()) return
      box.hidden = false
      history.replaceChildren()
      status.replaceChildren(element('p', '', 'No se pudo verificar la ejecución o sus permisos.'),
        button('Actualizar ejecuciones', outline, () => void load('list')))
    } finally {
      if (valid()) {
        ready = true
        sync()
      }
    }
  }
  queueMicrotask(() => void load('list'))
  return box
}
