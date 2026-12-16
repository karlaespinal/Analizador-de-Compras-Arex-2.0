import { config } from '../core/config.js'

export const invalidLink = 'El enlace de recuperación no es válido, venció o ya fue utilizado. Solicita uno nuevo.'
export const sameBrowser = 'Abre el enlace más reciente en el mismo navegador y dispositivo donde lo solicitaste. Si ya lo usaste, solicita uno nuevo.'

export function recoveryRedirect() {
  return new URL('/#/reset-password', window.location.origin).href
}

// auth-js 2.68 stores the recovery marker with the PKCE verifier. Its automatic
// code exchange emits SIGNED_IN, so classify the callback before creating a client.
export function readRecovery() {
  const url = new URL(window.location.href)
  const hash = url.hash.slice(1)
  const reset = hash.split('?')[0] === '/reset-password'
  const fragment = new URLSearchParams(reset ? hash.split('?')[1] : hash)
  const param = name => url.searchParams.get(name) || fragment.get(name)
  const code = param('code')
  const type = param('type')
  const error = param('error_code') || param('error') || param('error_description')
  const base = 'sb-' + new URL(config.supabaseUrl).hostname.split('.')[0] + '-auth-token'
  const key = base + '-arex-recovery'
  const verifierKey = base + '-code-verifier'
  let verifier, saved, otherVerifier
  try {
    if (code) {
      const stored = localStorage.getItem(verifierKey)
      if (JSON.parse(stored)?.endsWith('/PASSWORD_RECOVERY')) verifier = stored
      else otherVerifier = Boolean(stored)
    }
    saved = sessionStorage.getItem(key)
  } catch { /* Missing browser storage cannot authorize a password change. */ }

  const callback = code || type || param('token_hash') || param('access_token') || error
  const pkceRecovery = code && !otherVerifier
  if (!reset && type !== 'recovery' && !pkceRecovery && !(saved && !callback) && error !== 'otp_expired') return null

  const details = {
    key, code, verifier, verifierKey, error,
    resume: Boolean(saved && !callback),
    tokenHash: type === 'recovery' && param('token_hash'),
    access: type === 'recovery' && param('access_token'),
    refresh: type === 'recovery' && param('refresh_token'),
  }
  // Strip codes, tokens and provider errors before loading any further resources.
  window.history.replaceState(null, document.title, '/#/reset-password')
  return details
}

export async function openRecovery(details) {
  const { key, code, verifier, verifierKey, tokenHash, access, refresh, resume, error } = details
  if (!resume) sessionStorage.removeItem(key)
  if (error || (!resume && !code && !tokenHash && !(access && refresh))) {
    throw new Error(invalidLink)
  }
  if (code && !verifier) throw new Error(sameBrowser)

  const { createClient } = await import('@supabase/supabase-js')
  // Separate storage and broadcast channel. No recovery bearer is published
  // to regular app subscribers, including other tabs with an active login.
  const { auth } = createClient(config.supabaseUrl, config.supabaseAnonKey, {
    auth: {
      storage: sessionStorage, storageKey: key, persistSession: true,
      flowType: 'pkce', detectSessionInUrl: false, autoRefreshToken: false,
    },
  })
  const isolatedVerifier = key + '-code-verifier'
  try {
    let result
    if (resume) {
      result = await auth.getSession()
    } else if (code) {
      sessionStorage.setItem(isolatedVerifier, verifier)
      result = await auth.exchangeCodeForSession(code)
      if (!result.error && localStorage.getItem(verifierKey) === verifier) {
        localStorage.removeItem(verifierKey)
      }
    } else if (tokenHash) {
      result = await auth.verifyOtp({ token_hash: tokenHash, type: 'recovery' })
    } else {
      result = await auth.setSession({ access_token: access, refresh_token: refresh })
    }
    if (result.error || !result.data?.session?.user?.id) throw new Error(invalidLink)
    return auth
  } catch {
    sessionStorage.removeItem(key)
    throw new Error(invalidLink)
  } finally {
    sessionStorage.removeItem(isolatedVerifier)
  }
}
