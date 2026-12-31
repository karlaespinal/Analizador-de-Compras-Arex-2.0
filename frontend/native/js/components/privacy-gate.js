import { element } from '../core/dom.js'
import { requestApi } from '../services/api-client.js'

const version = '1.0'
const commitments = [
  ['Confidencialidad empresarial', 'La información proporcionada por los usuarios y las empresas no será comercializada ni utilizada para fines ajenos a los servicios autorizados.'],
  ['Procesamiento responsable de los datos', 'La información de carácter temporal será procesada para ejecutar los análisis solicitados y eliminada conforme a los mecanismos de retención y limpieza establecidos por la plataforma.'],
  ['Propiedad y control de la información', 'Los datos pertenecen a sus respectivos titulares. Los proyectos que el usuario decida guardar estarán sujetos a los controles de acceso, almacenamiento y eliminación establecidos para su organización.'],
  ['Inteligencia artificial responsable', 'Los servicios de inteligencia artificial deberán utilizar la información únicamente para ejecutar las operaciones solicitadas, respetando las condiciones de privacidad y tratamiento de datos de los proveedores configurados.'],
  ['Integridad y responsabilidad', 'AREX Analytics mantiene un compromiso con la protección de la información empresarial, el aislamiento entre organizaciones y el acceso autorizado a los recursos del sistema.'],
]

function shield() {
  const ns = 'http://www.w3.org/2000/svg'
  const svg = document.createElementNS(ns, 'svg')
  svg.setAttribute('viewBox', '0 0 32 32')
  svg.setAttribute('aria-hidden', 'true')
  const path = document.createElementNS(ns, 'path')
  path.setAttribute('d', 'M16 2 28 7v8q0 9-12 15Q4 24 4 15V7Z M10.5 15.5l4 4 7-8')
  svg.append(path)
  return svg
}

function content() {
  const body = element('section', 'privacy-copy')
  body.tabIndex = 0
  body.setAttribute('aria-label', 'Texto del compromiso')
  body.append(
    element('p', '', 'En AREX Analytics entendemos que la información es uno de los activos más valiosos de cada organización.'),
    element('p', '', 'Nuestra plataforma ha sido concebida para transformar datos en conocimiento, facilitando la toma de decisiones empresariales bajo principios de confidencialidad, transparencia, seguridad e integridad.'),
    element('p', '', 'Nuestro compromiso es respetar la propiedad de tu información y garantizar que su tratamiento responda exclusivamente a las funcionalidades y servicios autorizados.'),
  )
  const sections = element('ol')
  for (const [heading, description] of commitments) {
    const item = element('li')
    item.append(element('h3', '', heading), element('p', '', description))
    sections.append(item)
  }
  body.append(sections,
    element('p', 'privacy-context', 'Los proyectos guardados pueden incluir copias de tus fuentes. En Mi Espacio eliges guardar tablas privadas y, de forma opcional, el archivo completo. Cerrar sesión no elimina las copias guardadas. Los registros operativos y las copias de seguridad pueden conservarse durante plazos distintos. Al usar IA, el proveedor configurado puede recibir mensajes, datos de contexto o audio.'),
    element('blockquote', '', 'Nuestra misión es transformar tus datos en inteligencia, no apropiarnos de ellos.'),
  )
  return body
}

function control(text, style) {
  const button = element('button', style, text)
  button.type = 'button'
  return button
}

// La instancia pertenece a una sesión. Al cambiar de usuario se cancelan las respuestas tardías.
export function createPrivacyGate(root, { token, onAccepted, onSignOut }) {
  const controller = new AbortController()
  const screen = element('main', 'privacy-screen')
  // Keep the public sign-in view stable. Never leave a previous account's
  // dashboard visible while verifying the new session.
  const previous = root.querySelector(':scope > .auth-page')
  if (previous) {
    previous.inert = true
    previous.setAttribute('aria-busy', 'true')
  } else {
    root.replaceChildren()
  }

  const dialog = element('dialog', 'privacy-dialog')
  dialog.setAttribute('aria-labelledby', 'privacy-title')
  dialog.setAttribute('aria-describedby', 'privacy-subtitle')
  dialog.setAttribute('aria-modal', 'true')
  dialog.setAttribute('closedby', 'none')
  dialog.addEventListener('cancel', event => event.preventDefault())
  const header = element('header')
  const icon = element('div', 'privacy-shield')
  icon.append(shield())
  const titles = element('div')
  const title = element('h2', '', 'Tu información. Tu control.')
  title.id = 'privacy-title'
  title.tabIndex = -1
  const subtitle = element('p', '', 'Compromiso de privacidad e integridad empresarial.')
  subtitle.id = 'privacy-subtitle'
  titles.append(element('span', 'privacy-brand', 'AREX ANALYTICS'), title, subtitle)
  header.append(icon, titles)
  const footer = element('footer')
  const label = element('label')
  const check = element('input')
  check.type = 'checkbox'
  label.append(check, element('span', '', 'He leído y acepto el compromiso de privacidad e integridad de AREX Analytics.'))
  const message = element('p', 'privacy-error')
  message.setAttribute('role', 'alert')
  const actions = element('div', 'privacy-actions')
  const logout = control('Cerrar sesión', 'privacy-exit')
  const submit = control('Aceptar y continuar', 'privacy-submit')
  actions.append(logout, submit)
  footer.append(label, message, actions)
  const body = content()
  dialog.append(header, body, footer)
  let busy = false
  let pending = false
  function update() {
    label.hidden = !pending
    body.hidden = !pending
    submit.disabled = busy || (pending && !check.checked)
    check.disabled = busy
    logout.disabled = busy
    submit.textContent = busy ? 'Procesando…' : pending ? 'Aceptar y continuar' : 'Reintentar'
    dialog.setAttribute('aria-busy', String(busy))
  }
  function show(error = '') {
    message.textContent = error
    update()
    if (!dialog.open) {
      screen.replaceChildren(dialog)
      root.replaceChildren(screen)
      dialog.showModal()
      title.focus()
    }
  }
  async function verify(record = false) {
    if (busy || controller.signal.aborted) return
    busy = true
    message.textContent = ''
    update()
    const timeout = new AbortController()
    const cancel = () => timeout.abort()
    controller.signal.addEventListener('abort', cancel, { once: true })
    const timer = setTimeout(cancel, 15000)
    try {
      const data = await requestApi('/api/v1/privacy/' + (record ? 'accept' : 'status'), {
        token, companyId: null, signal: timeout.signal,
        ...(record ? { method: 'POST', body: { policy_version: version, accepted: true } } : {}),
      })
      if (controller.signal.aborted) return
      if (data?.policy_version !== version) throw new Error('version')
      if (data.accepted === true && typeof data.accepted_at === 'string' && Number.isFinite(Date.parse(data.accepted_at))) {
        onAccepted()
        return
      }
      if (record || data.accepted !== false || data.accepted_at !== null) throw new Error('receipt')
      pending = true
      show()
    } catch (error) {
      if (controller.signal.aborted) return
      const changed = error.status === 409 || error.message === 'version'
      if (changed) pending = false
      if (error.status === 401 || error.status === 403) {
        pending = false
        show(error.status === 401
          ? 'La sesión ha caducado. Cierra sesión y vuelve a ingresar.'
          : 'No se pudo autorizar el acceso al registro de privacidad. Contacta al administrador.')
        return
      }
      if (error.status === 404) {
        show('Este servidor todavía no ofrece el registro de privacidad. Contacta al administrador de AREX.')
        return
      }
      const reference = /^[a-f0-9]{32}$/.test(error.reference) ? ' Referencia ' + error.reference + '.' : ''
      show(changed ? 'La versión del compromiso cambió. Recarga la página para revisarla.'
        : 'No pudimos confirmar la aceptación. Comprueba tu conexión e inténtalo de nuevo.' + reference)
    } finally {
      clearTimeout(timer)
      controller.signal.removeEventListener('abort', cancel)
      busy = false
      update()
    }
  }
  check.addEventListener('change', update)
  submit.addEventListener('click', () => {
    if (!submit.disabled) void verify(pending)
  })
  logout.addEventListener('click', async () => {
    if (busy) return
    busy = true
    update()
    try { await onSignOut() } catch {
      if (!controller.signal.aborted) show('No se pudo cerrar sesión. Comprueba la conexión y vuelve a intentarlo.')
    } finally { busy = false; update() }
  })
  void verify()
  return () => {
    controller.abort()
    if (dialog.open) dialog.close()
    screen.remove()
    if (previous?.isConnected) {
      previous.inert = false
      previous.removeAttribute('aria-busy')
    }
  }
}
