import { currentRoute, navigate, observeNavigation } from './router.js'
import { protectedRoutes, publicRoutes } from './route-access.js'
import { createPrivacyGate } from '../components/privacy-gate.js'
import { renderAuthView } from '../components/auth-view.js'
import { renderAppShell } from '../layouts/app-shell.js?v=20261229-advanced-analysis'
import { disposeNativeModule } from '../modules/module-registry.js?v=20261220-phase6-mdm'
import { disposeArexChat } from '../modules/arex-chat.js?v=20261215-arex-voice'
import {
  getAuthState,
  initializeAuth,
  sendPasswordRecovery,
  signIn,
  signOut,
  signUp,
  subscribeAuth,
  updatePassword,
} from '../services/auth.js'
import { setDatasetOwner } from '../services/active-dataset.js'
import { getCompanyContext, loadCompanyContext, resetCompanyContext } from '../services/company-context.js'
import { getApiHealth, observePrivacyPending } from '../services/api-client.js'
import {
  loadAppearanceForUser,
  primeAppearanceForUser,
  resetAppearanceForSignedOutUser,
} from '../services/appearance.js'

const root = document.querySelector('#app')
let authState = getAuthState()
let apiStatus = 'checking'
let apiTimer
let pendingNotice
let viewError = ''
let theme = readTheme()
let mountedRoute = ''
let appearanceReadyUser = ''
let appearanceLoadingUser = ''

let privacySession = null

function clearPrivacy() {
  privacySession?.dispose?.()
  privacySession = null
}

function privacyReady(userId) {
  const token = authState.session?.access_token
  if (!userId || authState.passwordRecovery) {
    clearPrivacy()
    return true
  }
  if (privacySession?.userId === userId &&
      (privacySession.accepted || privacySession.token === token)) return privacySession.accepted

  clearPrivacy()
  setApiPolling(false)
  if (mountedRoute) disposeNativeModule(mountedRoute)
  mountedRoute = ''
  disposeArexChat()
  primeAppearanceForUser(userId)
  const current = { userId, token, accepted: false }
  privacySession = current
  current.dispose = createPrivacyGate(root, {
    token,
    onSignOut: async () => {
      await signOut({ clearSources: false })
      navigate('login')
    },
    onAccepted: () => {
      if (privacySession !== current || authState.session?.user?.id !== userId) return
      current.accepted = true
      current.dispose()
      current.dispose = null
      current.token = null
      render()
    },
  })
  return false
}

function readTheme() {
  try { return window.localStorage.getItem('arex-native-theme') === 'dark' ? 'dark' : 'light' } catch { return 'light' }
}

function applyTheme() {
  document.documentElement.dataset.theme = theme
  try { window.localStorage.setItem('arex-native-theme', theme) } catch { /* La preferencia sigue activa durante esta sesión. */ }
}

function loadingView(message) {
  const card = document.createElement('section')
  card.className = 'startup-state-card'
  const title = document.createElement('strong')
  title.textContent = 'AREX 2.0'
  const detail = document.createElement('p')
  detail.textContent = message
  card.append(title, detail)
  const state = document.createElement('main')
  state.className = 'startup-state'
  state.append(card)
  root.replaceChildren(state)
}

function setApiPolling(active) {
  if (!active) {
    if (apiTimer) window.clearInterval(apiTimer)
    apiTimer = undefined
    return
  }
  if (apiTimer) return
  const check = async () => {
    let nextStatus = 'online'
    try { await getApiHealth() } catch { nextStatus = 'offline' }
    if (nextStatus !== apiStatus) {
      apiStatus = nextStatus
      if (authState.session && !authState.loading) render()
    }
  }
  void check()
  apiTimer = window.setInterval(check, 15000)
}

function friendlyAuthError(error, mode) {
  const message = error instanceof Error ? error.message.toLowerCase() : ''
  if (message.includes('invalid login credentials')) return 'El correo o la contraseña no son correctos.'
  if (message.includes('email not confirmed')) return 'Confirma tu correo electrónico antes de iniciar sesión.'
  if (message.includes('password should be at least') || message.includes('password is too short')) return 'La contraseña debe tener al menos 8 caracteres.'
  if (message.includes('empresa') && (message.includes('duplicate') || message.includes('unique'))) return 'Ya existe una empresa con ese nombre y país. Contacta al administrador de esa empresa.'
  if (mode === 'signup') return 'No se pudo crear la cuenta. Revisa los datos o intenta iniciar sesión.'
  if (mode === 'recover') return 'No se pudo enviar el correo. Inténtalo nuevamente más tarde.'
  if (mode === 'reset-password') {
    if (error?.code === 'same_password') return 'Elige una contraseña diferente de la anterior.'
    if (error?.code === 'weak_password') return 'Elige una contraseña más segura según la política de tu cuenta.'
    if (message.includes('no coinciden')) return 'Las contraseñas no coinciden.'
    if (message.includes('8 caracteres')) return 'La contraseña debe tener al menos 8 caracteres.'
    return 'No se pudo actualizar la contraseña. Si tu enlace venció, solicita uno nuevo.'
  }
  return error instanceof Error ? error.message : 'No se pudo iniciar sesión. Inténtalo nuevamente.'
}

async function handleAuthSubmit(mode, values) {
  try {
    if (mode === 'login') {
      await signIn(values.email, values.password)
      return { navigate: 'dashboard' }
    }
    if (mode === 'signup') {
      if (values.password.length < 8) throw new Error('La contraseña debe tener al menos 8 caracteres.')
      if (values.password !== values.confirmPassword) throw new Error('Las contraseñas no coinciden.')
      const data = await signUp(values)
      if (data.session) return { navigate: 'dashboard' }
      return {
        navigate: 'login',
        notice: { kind: 'success', message: 'Registro recibido. Revisa tu correo y confirma la cuenta para activar el acceso a AREX.' },
      }
    }
    if (mode === 'recover') {
      await sendPasswordRecovery(values.email)
      return { message: 'Si el correo está registrado, recibirás instrucciones para recuperar la contraseña.' }
    }
    if (mode === 'reset-password') {
      if (values.password.length < 8) throw new Error('La contraseña debe tener al menos 8 caracteres.')
      if (values.password !== values.confirmPassword) throw new Error('Las contraseñas no coinciden.')
      const revoked = await updatePassword(values.password)
      return {
        navigate: 'login',
        notice: revoked
          ? { kind: 'success', message: 'Contraseña actualizada. Ya puedes iniciar sesión.' }
          : { kind: 'info', message: 'Contraseña actualizada. Cerramos la sesión en esta pestaña, pero no pudimos confirmar el cierre en Supabase.' },
      }
    }
    throw new Error('La operación solicitada no está disponible.')
  } catch (error) {
    throw new Error(friendlyAuthError(error, mode))
  }
}

async function cancelRecovery() {
  try {
    await signOut()
    navigate('login')
  } catch {
    viewError = 'No se pudo cerrar la sesión de recuperación. Inténtalo de nuevo.'
    render()
  }
}

function onSignOut() {
  signOut().then(() => navigate('login')).catch(() => {
    viewError = 'No se pudo cerrar sesión. Comprueba tu conexión e inténtalo nuevamente.'
    render()
  })
}

function handleNavigate(route, notice) {
  pendingNotice = notice
  viewError = ''
  navigate(route)
}

function render() {
  if (!root) return
  applyTheme()
  if (!authState.session) disposeArexChat()
  if (authState.loading) {
    loadingView('Comprobando la sesión segura…')
    return
  }

  if (authState.passwordRecovery && currentRoute() !== 'reset-password') {
    navigate('reset-password', { replace: true })
    return
  }
  const userId = authState.session?.user?.id ?? ''
  if (!userId && (appearanceReadyUser || appearanceLoadingUser)) {
    resetAppearanceForSignedOutUser()
    appearanceReadyUser = ''
    appearanceLoadingUser = ''
  }
  if (!privacyReady(userId)) return
  if (userId && !authState.passwordRecovery && appearanceReadyUser !== userId) {
    if (appearanceLoadingUser !== userId) {
      appearanceLoadingUser = userId
      primeAppearanceForUser(userId)
      const accessToken = authState.session.access_token
      void loadAppearanceForUser(userId, accessToken).finally(() => {
        if (authState.session?.user?.id !== userId) return
        appearanceReadyUser = userId
        appearanceLoadingUser = ''
        render()
      })
    }
    loadingView('Cargando tus preferencias de apariencia…')
    return
  }

  let route = currentRoute()
  if (mountedRoute && mountedRoute !== route) disposeNativeModule(mountedRoute)
  mountedRoute = route
  if (!route) {
    navigate(authState.session ? 'dashboard' : 'login', { replace: true })
    return
  }

  if (route === 'reset-password' && !authState.passwordRecovery) {
    if (!pendingNotice) pendingNotice = { kind: 'error', message: 'Abre primero el enlace válido de recuperación enviado a tu correo.' }
    navigate('login', { replace: true })
    return
  }

  const isPublicRoute = publicRoutes.has(route)
  if (!isPublicRoute && !authState.session) {
    navigate('login', { replace: true })
    return
  }
  if (authState.session && isPublicRoute && route !== 'reset-password') {
    navigate('dashboard', { replace: true })
    return
  }
  if (!isPublicRoute && !protectedRoutes.has(route)) {
    navigate('dashboard', { replace: true })
    return
  }

  setApiPolling(Boolean(authState.session))
  if (isPublicRoute) {
    const mode = route || 'login'
    const notice = pendingNotice
    pendingNotice = undefined
    renderAuthView(root, {
      mode,
      configured: authState.configured,
      callbackError: authState.callbackError,
      clientError: authState.clientError,
      notice: viewError ? { kind: 'error', message: viewError } : notice,
      onSubmit: handleAuthSubmit,
      onNavigate: handleNavigate,
      onCancelRecovery: cancelRecovery,
    })
    return
  }

  const companyContextBeforeLoad = getCompanyContext()
  if (companyContextBeforeLoad.userId !== userId) {
    void loadCompanyContext(userId, authState.session.access_token)
  }
  const companyContext = getCompanyContext()
  const shellNotice = viewError
    ? { kind: 'error', message: viewError }
    : companyContext.error
      ? { kind: 'error', message: `No se pudo cargar el contexto empresarial: ${companyContext.error}` }
      : undefined
  viewError = ''
  renderAppShell(root, {
    route,
    user: authState.session.user,
    accessToken: authState.session.access_token,
    apiStatus,
    theme,
    notice: shellNotice,
    companyContext,
    onNavigate: (destination) => navigate(destination),
    onToggleTheme: () => {
      theme = theme === 'dark' ? 'light' : 'dark'
      applyTheme()
      render()
    },
    onSignOut,
  })
}

// Una pestaña ya abierta puede recibir la exigencia tras cambiar la política.
observePrivacyPending(token => {
  if (!privacySession?.accepted || authState.session?.access_token !== token) return
  clearPrivacy()
  render()
  resetCompanyContext()
})

observeNavigation(() => {
  // Same-document email callbacks only trigger hashchange. Bootstrap them
  // before the normal router can replace the fragment or open the shell.
  const hash = window.location.hash
  if (hash.startsWith('#/reset-password?') || /[#&]type=recovery(?:&|$)/.test(hash)
      || hash.startsWith('#error=')) {
    window.location.reload()
    return
  }
  render()
})
subscribeAuth((nextState) => {
  authState = nextState
  setDatasetOwner(nextState.session?.user?.id ?? '')
  if (!nextState.session?.user?.id) {
    clearPrivacy()
    resetCompanyContext()
  }
  render()
})

window.addEventListener('arex:company-context-updated', () => {
  if (authState.session) render()
})
window.addEventListener('arex:active-company-changed', () => {
  if (!authState.session) return
  if (mountedRoute) {
    disposeNativeModule(mountedRoute)
    mountedRoute = ''
  }
  render()
})
window.addEventListener('arex:advanced-analysis-visibility-changed', () => {
  if (authState.session) render()
})

void initializeAuth()
