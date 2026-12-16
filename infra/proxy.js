export const singleton = 'arex-singleton'

const names = [
  'SUPABASE_URL', 'SUPABASE_ANON_KEY',
  'AREX_DB_ENDPOINT_ALLOWLIST',
  'AREX_OPENAI_TRANSCRIPTION_MODEL', 'AREX_OPENAI_MODEL', 'AREX_GEMINI_MODEL',
  'AREX_CLAUDE_MODEL', 'AREX_CONCURRENCY', 'OPENBLAS_NUM_THREADS',
  'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS',
]

export function environment(env) {
  // Dashboard bindings may be JSON numbers. Container environment values must be strings.
  if (Number.isSafeInteger(env.AREX_CONCURRENCY) && env.AREX_CONCURRENCY > 0) {
    env = { ...env, AREX_CONCURRENCY: String(env.AREX_CONCURRENCY) }
  }
  return Object.fromEntries(names.filter(k => typeof env[k] === 'string' && env[k])
    .map(k => [k, env[k]]))
}

export async function proxy(request, env) {
  const start = Date.now()
  let response
  try {
    // Reserve infrastructure headers for internal use.
    if (request.headers.has('cf-container-target-port')) {
      request = new Request(request)
      request.headers.delete('cf-container-target-port')
    }
    const instance = env.AREX.getByName(singleton)
    const upstream = await instance.fetch(request)
    response = new Response(upstream.body, upstream)
  } catch {
    response = new Response('Servicio temporalmente no disponible', { status: 503 })
  }
  response.headers.set('Cache-Control', 'private, no-store, no-transform')
  console.log(JSON.stringify({ status: response.status, headersMs: Date.now() - start }))
  return response
}
