import { button, element } from '../core/dom.js'
import { requestView } from '../services/agent.js'

const outline = 'data-native-button data-native-button--outline'

export function publicationPanel(task, api, active) {
  const root = element('section', 'arex-publication')
  const endpoint = '/api/v1/arex/project-runs/' + task.id + '/dashboard'
  const valid = () => root.isConnected && active()
  const action = () => button('Preparar Dashboard', outline, () => void prepare())

  function showSaved(saved) {
    root.replaceChildren(element('strong', '', 'Dashboard guardado · Versión ' + saved.version),
      button('Abrir Dashboard', 'data-native-button', () => {
        if (valid()) requestView({ type: 'navigate', route: 'dashboard', saved: { ...saved, execute: true } })
      }))
  }

  async function publish(plan) {
    if (!valid()) return
    const { decision, plan_hash, company_id, audience, model_id, version, revision } = plan
    root.replaceChildren(element('p', '', 'Verificando los indicadores en el modelo publicado…'))
    try {
      const saved = await api(endpoint, { method: 'POST', body: {
        decision, plan_hash, company_id, audience, model_id, version, revision,
        approve_model: true, approve_dashboard: true,
      } })
      if (valid()) showSaved(saved)
    } catch {
      if (valid()) root.replaceChildren(element('p', '', 'No se pudo confirmar el tablero. Vuelve a preparar el plan para comprobar si el modelo ya está publicado.'), action())
    }
  }

  async function prepare() {
    if (!valid()) return
    root.replaceChildren(element('p', '', 'Comprobando la revisión y cada visualización…'))
    try {
      const plan = await api(endpoint + '-preview', { method: 'POST' })
      if (!valid()) return
      if (plan.saved) return showSaved(plan.saved)
      const audience = plan.audience === 'company'
        ? 'Todos los miembros con acceso a la empresa activa · ' + plan.company_id
        : 'Solo tú · Espacio personal'
      const cards = element('ul')
      for (const title of plan.widgets) cards.append(element('li', '', title))
      const approve = button('Confirmar y crear Dashboard', 'data-native-button', () => void publish(plan), { disabled: true })
      function consent(text) {
        const label = element('label')
        const input = element('input')
        input.type = 'checkbox'
        input.addEventListener('change', () => {
          approve.disabled = !model.input.checked || !dashboard.input.checked
        })
        label.append(input, element('span', '', text))
        return { label, input }
      }
      const model = consent(plan.reuse ? 'Autorizo reutilizar esta versión del modelo.' : 'Autorizo publicar el modelo para la audiencia indicada.')
      const dashboard = consent('Autorizo crear un tablero nuevo para esa misma audiencia.')
      root.replaceChildren(element('strong', '', plan.name), element('p', '', audience),
        element('p', '', plan.model_name + ' · Versión ' + plan.version + ' · Revisión de origen ' + plan.revision),
        element('p', '', plan.groups + ' filas agregadas por familia y artículo · ' + plan.metrics.join(' · ')),
        element('small', '', 'Los filtros del tablero solo pueden acotar la selección publicada. Se conservan los tableros anteriores.'),
        cards, element('small', '', 'Aprobación válida hasta ' + new Date(plan.expires_at).toLocaleString('es-BO')),
        model.label, dashboard.label, approve,
        button('Volver sin publicar', outline, () => root.replaceChildren(action())))
    } catch (error) {
      if (valid()) root.replaceChildren(element('p', '', error.message || 'No se pudo preparar la publicación.'), action())
    }
  }

  root.append(action())
  return root
}
