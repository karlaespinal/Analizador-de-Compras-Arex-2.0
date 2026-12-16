const runtime = globalThis.AREX_CONFIG ?? {}

function value(name, fallback = '') {
  const candidate = runtime[name]
  return typeof candidate === 'string' ? candidate.trim() || fallback : fallback
}

export const config = Object.freeze({
  apiBaseUrl: value('apiBaseUrl', globalThis.location?.origin ?? '').replace(/\/$/, ''),
  supabaseUrl: value('supabaseUrl').replace(/\/$/, ''),
  supabaseAnonKey: value('supabaseAnonKey'),
  authRedirectUrl: value('authRedirectUrl'),
})
