import { countryField } from './country-field.js'
import { legalLinks } from './legal-links.js'

function element(tagName, className = '', text = '') {
  const node = document.createElement(tagName)
  if (className) node.className = className
  if (text) node.textContent = text
  return node
}

function makeField({ name, label, type = 'text', autocomplete, required = true, placeholder = '', maxLength = 254, minLength }) {
  const wrapper = element('label', 'auth-field')
  const caption = element('span', '', label)
  const input = document.createElement('input')
  input.name = name
  input.type = type
  input.autocomplete = autocomplete
  input.required = required
  input.maxLength = maxLength
  input.placeholder = placeholder
  if (minLength) input.minLength = minLength
  wrapper.append(caption, input)
  return wrapper
}

function showFeedback(container, kind, message) {
  container.className = `auth-feedback auth-feedback--${kind}`
  container.textContent = message
  container.hidden = false
}

const modeDetails = {
  login: {
    title: 'Te damos la bienvenida',
    description: 'Inicia sesión para continuar a tu espacio de trabajo.',
    submit: 'Iniciar sesión',
  },
  signup: {
    title: 'Crea tu cuenta',
    description: 'Registra tu usuario y espacio empresarial para comenzar.',
    submit: 'Crear cuenta',
  },
  recover: {
    title: 'Recupera tu acceso',
    description: 'Te enviaremos un enlace seguro para restablecer tu contraseña.',
    submit: 'Enviar enlace de recuperación',
  },
  'reset-password': {
    title: 'Nueva contraseña',
    description: 'Usa al menos 8 caracteres y una contraseña diferente de la anterior.',
    submit: 'Actualizar contraseña',
  },
}

export function renderAuthView(root, { mode, configured, callbackError, clientError, notice, onSubmit, onNavigate, onCancelRecovery }) {
  const details = modeDetails[mode] ?? modeDetails.login
  const page = element('main', 'auth-page')
  const story = element('section', 'auth-story')
  story.setAttribute('aria-label', 'AREX, inteligencia para compras')

  const brand = element('div', 'auth-brand')
  const mark = element('span', 'auth-brand-mark', 'A')
  const name = element('span', 'auth-brand-copy')
  name.append(element('strong', '', 'AREX'), element('small', '', 'INTELLIGENCE'))
  brand.append(mark, name)

  const storyCopy = element('div', 'auth-story-content')
  storyCopy.append(
    element('span', 'auth-eyebrow', 'ANÁLISIS Y PLANIFICACIÓN DE COMPRAS'),
    element('h1', '', ''),
    element('p', '', 'AREX Intelligence reúne tus ventas, compras e inventarios. Analiza indicadores, estima la demanda y planifica cuánto comprar y cuándo hacerlo.'),
  )
  const headline = storyCopy.querySelector('h1')
  headline.append(document.createTextNode('Tu inventario hoy.'))
  headline.append(document.createElement('br'))
  headline.append(element('span', '', 'Tus próximas compras.'))
  const external = element('div', 'auth-external')
  const label = element('strong', '', 'Google Drive y Google Sheets')
  label.append(element('small', '', 'Piloto privado'))
  external.append(label, element('p', '', 'En el piloto puedes seleccionar archivos para analizarlos y actualizar tus indicadores. AREX solo lee los originales. Puedes retirar el acceso en Integraciones.'))
  storyCopy.append(external)
  const footer = element('div', 'auth-story-footer')
  const support = element('a', '', 'soporte@arexanalytics.com')
  support.href = 'mailto:soporte@arexanalytics.com'
  footer.append(support)
  story.append(brand, storyCopy, footer)
  const decorationOne = element('div', 'auth-decoration auth-decoration--one')
  const decorationTwo = element('div', 'auth-decoration auth-decoration--two')
  decorationOne.setAttribute('aria-hidden', 'true')
  decorationTwo.setAttribute('aria-hidden', 'true')
  story.append(decorationOne, decorationTwo)

  const formSide = element('section', 'auth-form-side')
  const card = element('div', 'auth-form-card')
  const heading = element('div', 'auth-form-heading')
  heading.append(element('span', 'auth-form-icon', '◈'))
  const titleGroup = element('div')
  titleGroup.append(element('p', 'auth-kicker', 'ACCESO A AREX'), element('h2', '', details.title), element('p', 'auth-description', details.description))
  heading.append(titleGroup)

  const feedback = element('div', 'auth-feedback')
  feedback.setAttribute('role', 'status')
  feedback.setAttribute('aria-live', 'polite')
  feedback.hidden = true
  const initialMessage = clientError || callbackError || (configured ? '' : 'No se pudo cargar la configuración de acceso. Vuelve a intentarlo.')
  if (initialMessage) showFeedback(feedback, clientError || callbackError ? 'error' : 'info', initialMessage)
  else if (notice?.message) showFeedback(feedback, notice.kind ?? 'success', notice.message)

  card.append(heading, feedback)
  formSide.append(card)
  page.append(story, formSide)
  if (!configured) {
    const retry = element('button', 'auth-submit', 'Reintentar')
    retry.type = 'button'
    retry.addEventListener('click', () => window.location.reload())
    card.append(retry, legalLinks())
    root.replaceChildren(page)
    return
  }

  const form = element('form', 'auth-form')
  form.noValidate = false
  if (mode === 'signup') {
    form.append(
      makeField({ name: 'fullName', label: 'Nombre completo', autocomplete: 'name', maxLength: 120 }),
      makeField({ name: 'companyName', label: 'Nombre de la empresa', autocomplete: 'organization', maxLength: 160 }),
    )
    form.append(
      countryField(),
      makeField({ name: 'tradeName', label: 'Nombre comercial (opcional)', autocomplete: 'organization', required: false, maxLength: 160 }),
    )
  }
  if (mode !== 'reset-password') form.append(makeField({ name: 'email', label: 'Correo electrónico', type: 'email', autocomplete: 'email' }))
  if (mode === 'login') {
    form.append(makeField({ name: 'password', label: 'Contraseña', type: 'password', autocomplete: 'current-password', maxLength: 128 }))
    const recoverButton = element('button', 'auth-text-button auth-forgot-link', '¿Olvidaste tu contraseña?')
    recoverButton.type = 'button'
    recoverButton.addEventListener('click', () => onNavigate('recover'))
    form.append(recoverButton)
  }
  if (mode === 'signup' || mode === 'reset-password') {
    form.append(
      makeField({ name: 'password', label: mode === 'reset-password' ? 'Nueva contraseña' : 'Contraseña', type: 'password', autocomplete: 'new-password', minLength: 8, maxLength: 128 }),
      makeField({ name: 'confirmPassword', label: 'Confirmar contraseña', type: 'password', autocomplete: 'new-password', minLength: 8, maxLength: 128 }),
    )
  }
  if (mode === 'reset-password') {
    const toggle = element('button', 'auth-text-button auth-forgot-link', 'Mostrar contraseñas')
    toggle.type = 'button'
    toggle.setAttribute('aria-pressed', 'false')
    toggle.addEventListener('click', () => {
      const visible = toggle.getAttribute('aria-pressed') !== 'true'
      for (const input of form.querySelectorAll('input')) input.type = visible ? 'text' : 'password'
      toggle.setAttribute('aria-pressed', String(visible))
      toggle.textContent = visible ? 'Ocultar contraseñas' : 'Mostrar contraseñas'
    })
    form.append(toggle)
  }
  const submit = element('button', 'auth-submit', details.submit)
  submit.type = 'submit'
  form.append(submit)

  form.addEventListener('submit', async (event) => {
    event.preventDefault()
    feedback.hidden = true
    if (!form.reportValidity()) return
    const values = Object.fromEntries(new FormData(form).entries())
    submit.disabled = true
    submit.textContent = 'Procesando…'
    try {
      const result = await onSubmit(mode, values)
      if (result?.message) showFeedback(feedback, result.kind ?? 'success', result.message)
      if (result?.navigate) onNavigate(result.navigate, result.notice)
    } catch (error) {
      showFeedback(feedback, 'error', error instanceof Error ? error.message : 'No se pudo completar la solicitud. Inténtalo nuevamente.')
    } finally {
      if (submit.isConnected && !page.inert) {
        submit.disabled = false
        submit.textContent = details.submit
      }
    }
  })

  card.append(form)
  const modeSwitch = element('div', 'auth-mode-switch')
  if (mode === 'login') {
    modeSwitch.append(document.createTextNode('¿Aún no tienes cuenta? '))
    const createAccount = element('button', 'auth-text-button', 'Crear cuenta')
    createAccount.type = 'button'
    createAccount.addEventListener('click', () => onNavigate('signup'))
    modeSwitch.append(createAccount)
  } else if (mode === 'signup') {
    modeSwitch.append(document.createTextNode('¿Ya tienes una cuenta? '))
    const goLogin = element('button', 'auth-text-button', 'Iniciar sesión')
    goLogin.type = 'button'
    goLogin.addEventListener('click', () => onNavigate('login'))
    modeSwitch.append(goLogin)
  } else {
    const back = element('button', 'auth-text-button auth-back-button', 'Volver al inicio de sesión')
    back.type = 'button'
    back.addEventListener('click', () => {
      if (mode === 'reset-password') onCancelRecovery()
      else onNavigate('login')
    })
    modeSwitch.append(back)
  }

  card.append(modeSwitch, element('p', 'auth-privacy-note', 'Tu contraseña se gestiona de forma segura mediante Supabase.'))
  card.append(legalLinks('Documentos de acceso y registro'))
  root.replaceChildren(page)
}
