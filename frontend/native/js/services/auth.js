import { config } from '../core/config.js'
import { invalidLink, openRecovery, readRecovery, recoveryRedirect, sameBrowser } from './password-recovery.js'

let recoveryAuth
let recoveryStorageKey
let clientPromise
let client
let authSubscription
let initialization
const subscribers = new Set()
const state = {
  configured: Boolean(config.supabaseUrl && config.supabaseAnonKey),
  loading: true,
  session: null,
  passwordRecovery: false,
  callbackError: '',
  clientError: '',
}

function publish(changes) {
  Object.assign(state, changes)
  for (const subscriber of subscribers) subscriber({ ...state })
}

function getClient() {
  if (!state.configured) return Promise.resolve(null)
  if (!clientPromise) {
    clientPromise = import('@supabase/supabase-js').then(({ createClient }) => {
      client = createClient(config.supabaseUrl, config.supabaseAnonKey, {
        auth: {
          autoRefreshToken: true,
          detectSessionInUrl: true,
          flowType: 'pkce',
          persistSession: true,
        },
      })
      watchAuth(client.auth)
      return client
    })
  }
  return clientPromise
}

function routeHash() {
  return window.location.hash.startsWith('#/') ? window.location.hash : ''
}

function removeCallbackParameters(url, removeHashErrors = false) {
  for (const name of ['token_hash', 'type', 'error', 'error_description', 'error_code']) {
    url.searchParams.delete(name)
  }
  const preservedHash = removeHashErrors ? '' : routeHash()
  window.history.replaceState(null, document.title, `${url.pathname}${url.search}${preservedHash}`)
}

function watchAuth(auth) {
  const { data } = auth.onAuthStateChange((event, session) => {
    if (event === 'INITIAL_SESSION') return
    if (event === 'PASSWORD_RECOVERY' && session) {
      recoveryAuth = auth
      publish({ session: null, passwordRecovery: true, callbackError: '' })
      return
    }
    if (recoveryAuth || state.loading) return
    publish({ session, callbackError: '' })
  })
  authSubscription = data.subscription
}

function callbackDetails() {
  const url = new URL(window.location.href)
  const hashParams = new URLSearchParams(url.hash.slice(1))
  const tokenHash = url.searchParams.get('token_hash')
  const otpType = url.searchParams.get('type')
  const callbackError = url.searchParams.has('error') || url.searchParams.has('error_description')
    || hashParams.has('error') || hashParams.has('error_description')
  return { url, tokenHash, otpType, callbackError }
}

async function processCallback(supabase, details) {
  const { url, tokenHash, otpType, callbackError } = details
  const hasOtpParameters = url.searchParams.has('token_hash') || url.searchParams.has('type')
  if (hasOtpParameters) {
    removeCallbackParameters(url)
    const supportedTypes = ['email', 'signup', 'invite', 'magiclink', 'email_change']
    if (!tokenHash || !otpType || !supportedTypes.includes(otpType)) {
      publish({ callbackError: 'El enlace no es válido. Solicita otro correo e inténtalo de nuevo.' })
      return true
    }
    try {
      const type = otpType === 'signup' ? 'email' : otpType
      const { data, error } = await supabase.auth.verifyOtp({ token_hash: tokenHash, type })
      if (error) throw error
      publish({ session: data.session, callbackError: '' })
    } catch {
      publish({ callbackError: 'El enlace venció o ya fue utilizado. Solicita uno nuevo e inténtalo otra vez.' })
    }
    return true
  }
  if (callbackError) {
    removeCallbackParameters(url, true)
    publish({ callbackError: 'El enlace venció o no es válido. Solicita otro correo e inténtalo de nuevo.' })
    return true
  }
  return false
}

export function subscribeAuth(callback) {
  subscribers.add(callback)
  callback({ ...state })
  return () => subscribers.delete(callback)
}

export function getAuthState() {
  return { ...state }
}

export function initializeAuth() {
  if (initialization) return initialization
  initialization = (async () => {
    if (!state.configured) {
      publish({ loading: false })
      return { ...state }
    }
    try {
      const recovery = readRecovery()
      if (recovery) {
        try {
          recoveryAuth = await openRecovery(recovery)
          recoveryStorageKey = recovery.key
          watchAuth(recoveryAuth)
          publish({ passwordRecovery: true, session: null, callbackError: '' })
        } catch (error) {
          const message = error.message === sameBrowser ? sameBrowser : invalidLink
          publish({ session: null, passwordRecovery: false, callbackError: message })
        }
      } else {
        const callback = callbackDetails()
        const supabase = await getClient()
        if (!await processCallback(supabase, callback)) {
          const { data, error } = await supabase.auth.getSession()
          if (error) throw error
          if (!recoveryAuth) publish({ session: data.session, callbackError: '' })
        }
      }
    } catch {
      publish({ clientError: 'No se pudo conectar con Supabase. Revisa la configuración pública y la disponibilidad del SDK.' })
    } finally {
      publish({ loading: false })
    }
    return { ...state }
  })()
  return initialization
}

async function requireClient() {
  const supabase = client ?? await getClient()
  if (!supabase) throw new Error('No se pudo cargar la configuración de acceso. Recarga la página.')
  return supabase
}

export async function signIn(email, password) {
  const supabase = await requireClient()
  const { data, error } = await supabase.auth.signInWithPassword({ email: email.trim().toLowerCase(), password })
  if (error) throw error
  return data
}

export async function signUp({ email, password, fullName, companyName, country, tradeName }) {
  const supabase = await requireClient()
  const { data, error } = await supabase.auth.signUp({
    email: email.trim().toLowerCase(),
    password,
    options: {
      emailRedirectTo: config.authRedirectUrl || new URL('./', window.location.href).href,
      data: {
        full_name: fullName.trim(),
        company_name: companyName.trim(),
        country: country.trim(),
        company_trade_name: tradeName.trim() || null,
      },
    },
  })
  if (error) throw error
  return data
}

export async function sendPasswordRecovery(email) {
  const supabase = await requireClient()
  const { error } = await supabase.auth.resetPasswordForEmail(email.trim().toLowerCase(), {
    redirectTo: recoveryRedirect(),
  })
  if (error) throw error
}

async function finishRecovery() {
  let revoked = false
  try {
    const { error } = await recoveryAuth.signOut({ scope: 'local' })
    revoked = !error
  } catch {
    // The password may already have changed. Never submit it a second time.
  }
  if (!revoked && !recoveryStorageKey) throw new Error('No se pudo cerrar la sesión.')
  if (recoveryStorageKey) sessionStorage.removeItem(recoveryStorageKey)
  authSubscription?.unsubscribe()
  recoveryAuth = null
  recoveryStorageKey = null
  window.history.replaceState(null, document.title, '/#/login')
  publish({ session: null, passwordRecovery: false, callbackError: '' })
  return revoked
}

export async function updatePassword(password) {
  if (!state.passwordRecovery || !recoveryAuth) throw new Error(invalidLink)
  const { error } = await recoveryAuth.updateUser({ password })
  if (error) throw error
  return finishRecovery()
}

export async function signOut({ clearSources = true } = {}) {
  if (recoveryAuth) return finishRecovery()
  const supabase = await requireClient()
  try {
    const token = clearSources ? (await supabase.auth.getSession()).data.session?.access_token : null
    if (token) {
      const controller = new AbortController()
      const timeout = window.setTimeout(() => controller.abort(), 1500)
      try {
        await fetch(`${config.apiBaseUrl}/api/v1/data/sources`, {
          method: 'DELETE',
          headers: { Authorization: `Bearer ${token}` },
          credentials: 'omit',
          signal: controller.signal,
        })
      } finally {
        window.clearTimeout(timeout)
      }
    }
  } catch {
    // La expiración TTL del backend es el respaldo si la limpieza no está disponible.
  }
  const { error } = await supabase.auth.signOut()
  if (error) throw error
}

export function disposeAuth() {
  authSubscription?.unsubscribe()
  subscribers.clear()
}