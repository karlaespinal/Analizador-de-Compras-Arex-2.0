import { button, element, feedback } from '../core/dom.js'
import { getActiveCompanyId } from './active-company.js'
import { requestApi } from './api-client.js'
import { updateViews } from './agent.js'

const style = 'data-native-button data-native-button--outline'

export function saveTransformation(proposal) {
  const operaciones = proposal.operations.map(({ affected_rows, resolved_filters, ...op }) => {
    if (op.selected_rows || resolved_filters?.some(f => f.selected_codes)) {
      throw new Error('Para reutilizar la selección indica filtros explícitos.')
    }
    if (op.previous) {
      if (!resolved_filters || resolved_filters.some(f => f.projection_view)) {
        throw new Error('Para guardar esta selección, solicita el cambio con filtros explícitos.')
      }
      delete op.previous
      op.filters = resolved_filters
    }
    return op
  })
  if (!window.confirm('El archivo incluirá los valores y filtros de esta propuesta. Guárdalo en un lugar privado.')) return
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([JSON.stringify({ format: 'arex-proyectado-1', operaciones }, null, 2)],
    { type: 'application/json' }))
  link.download = 'transformacion-arex.json'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(link.href), 30000)
}

export function detailActions(current, isCurrent) {
  const { result_id, version = 0 } = current.calculation
  const company_id = current.companyId || null
  const token = current.accessToken
  const query = current.query
  const valid = () => isCurrent() && company_id === getActiveCompanyId() &&
    current.calculation?.result_id === result_id && (current.calculation.version ?? 0) === version
  const box = element('details', 'projected-detail-actions')
  const summary = element('summary', '', 'Transformaciones e historial' +
    (query.undo_steps ? ' · ' + query.undo_steps + ' cambios disponibles' : ''))
  const tools = element('div', 'projected-detail-buttons')
  const output = element('div')
  box.append(summary, element('p', '', 'AREX edita una copia temporal. Excel y CSV incluyen todas las filas con las columnas visibles en su orden actual.'), tools, output)
  let busy = false
  let pending
  async function execute(action) {
    if (busy || !valid()) return
    busy = true
    try {
      await action()
    } catch (error) {
      output.append(feedback('error', error.message || 'No se pudo completar la operación.'))
    } finally {
      busy = false
    }
  }
  async function send(path, body) {
    if (!valid()) throw new Error('Cambió el resultado o la empresa.')
    const result = await requestApi('/api/v1/arex/' + path, {
      method: 'POST', token, body: { ...body, company_id },
    })
    if (valid()) updateViews(result)
  }
  function preview(operaciones) {
    return execute(async () => {
      if (pending) throw new Error('Confirma o descarta primero la propuesta pendiente.')
      const proposal = await requestApi('/api/v1/arex/projected/preview', {
        method: 'POST', token,
        body: { result_id, version, company_id, operaciones,
          projection_view: { ...current.filters, search: current.search, only_purchase: current.onlyPurchase } },
      })
      if (!valid()) return
      pending = proposal.proposal_id
      const path = 'actions/' + encodeURIComponent(pending)
      const sample = element('pre', '', JSON.stringify({
        cambios: proposal.operations, antes: proposal.before_sample, después: proposal.after_sample,
      }, null, 2))
      output.replaceChildren(element('strong', '', proposal.summary), sample)
      if (proposal.impact != null) output.append(element('p', '', 'Variación de inversión · ' + proposal.impact))
      for (const warning of proposal.warnings) output.append(element('p', '', warning))
      const actions = element('div', 'projected-detail-buttons')
      actions.append(button('Confirmar cambios', 'data-native-button', () => execute(() => send(path + '/apply', { confirmation: pending }))),
        button('Descartar', style, () => execute(async () => {
          await requestApi('/api/v1/arex/' + path + (company_id ? '?company_id=' + encodeURIComponent(company_id) : ''),
            { method: 'DELETE', token })
          pending = null
          output.replaceChildren()
        })))
      output.append(actions)
    })
  }
  const input = document.createElement('input')
  input.type = 'file'
  input.accept = '.json'
  input.hidden = true
  input.addEventListener('change', async () => {
    const file = input.files?.[0]
    input.value = ''
    if (!file) return
    try {
      if (file.size > 120000) throw new Error()
      const data = JSON.parse(await file.text())
      if (data?.format !== 'arex-proyectado-1' || !Array.isArray(data.operaciones)) throw new Error()
      await preview(data.operaciones)
    } catch {
      output.append(feedback('error', 'Selecciona una transformación JSON guardada desde el chat de AREX.'))
    }
  })
  tools.append(input, button('Cargar transformación', style, () => input.click()))
  if (query.undo_steps) {
    tools.append(button('Deshacer último cambio', style, () => {
      if (window.confirm('¿Deshacer el último cambio confirmado en este detalle?')) {
        void execute(() => send('projected/undo', { result_id, version, selected: true }))
      }
    }))
    const history = element('ol')
    for (const item of query.history) history.append(element('li', '', item))
    box.append(history)
  }
  for (const column of query.hidden_columns ?? []) {
    tools.append(button('Mostrar ' + column, style, () => preview([{ op: 'show_column', column }])))
  }
  return box
}
