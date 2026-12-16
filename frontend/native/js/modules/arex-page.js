import { button, element, feedback } from '../core/dom.js'

export function renderArexPage(container) {
  const page = element('section', 'arex-native-page')
  const heading = element('header', 'data-native-heading')
  heading.append(element('p', 'data-native-eyebrow', 'AREX 2.0 · INTELIGENCIA'), element('h1', '', 'AREX IA'), element('p', '', 'Asistente conversacional para compras, abastecimiento e inventarios.'))
  const card = element('section', 'data-native-card arex-native-page-card')
  card.append(element('span', 'data-native-icon', '✦'), element('div'))
  card.lastChild.append(element('span', 'data-native-kicker', 'ASISTENTE CON IA'), element('h2', '', 'Abre Arex desde cualquier módulo'), element('p', '', 'El chat conserva la conversación durante la navegación y muestra respuestas del proveedor seleccionado cuando el servidor tiene su clave configurada.'))
  card.lastChild.append(button('Abrir chat', 'data-native-button', () => window.dispatchEvent(new Event('arex:open-chat'))))
  const limits = element('section', 'arex-native-page-limits')
  limits.append(element('strong', '', 'Alcance actual'), feedback('info', 'Consulta datos y pronósticos por texto o micrófono. Revisa las muestras y confirma cada edición antes de aplicarla.'))
  page.append(heading, card, limits)
  container.append(page)
}