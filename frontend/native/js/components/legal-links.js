import { element } from '../core/dom.js'

export function legalLinks(label = 'Documentos legales') {
  if (globalThis.AREX_CONFIG?.legalDocuments === false) return document.createDocumentFragment()
  const links = element('nav', 'legal-links')
  links.setAttribute('aria-label', label)
  for (const [path, title] of [['/privacidad', 'Política de privacidad'], ['/terminos', 'Condiciones del servicio']]) {
    const link = element('a', '', title)
    link.href = path
    link.target = '_blank'
    link.rel = 'noopener noreferrer'
    link.setAttribute('aria-label', title + ' (se abre en otra pestaña)')
    links.append(link)
  }
  return links
}

export function legalSettings() {
  if (globalThis.AREX_CONFIG?.legalDocuments === false) return document.createDocumentFragment()
  const card = element('section', 'data-native-card space-panel legal-settings')
  card.append(element('h2', '', 'Legal y privacidad'),
    element('p', 'space-note', 'Consulta cómo utiliza AREX Intelligence tus datos y cómo ejercer tus derechos.'),
    legalLinks('Documentos de Configuraciones'))
  return card
}
