export const singleton = 'arex-singleton'

const names = [
  'SUPABASE_URL', 'SUPABASE_ANON_KEY',
  'AREX_DB_ENDPOINT_ALLOWLIST',
  'AREX_DATA_USER_MIB', 'AREX_DATA_COMPANY_MIB', 'AREX_DATA_CACHE_MIB', 'AREX_DATASET_MIB', 'AREX_DATASETS_TOTAL',
  'AREX_DATASETS_PER_USER', 'AREX_DATA_IDLE_MINUTES',
  'AREX_OPENAI_TRANSCRIPTION_MODEL', 'AREX_OPENAI_MODEL', 'AREX_GEMINI_MODEL',
  'AREX_CLAUDE_MODEL', 'AREX_CONCURRENCY', 'OPENBLAS_NUM_THREADS',
  'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS',
]

export function environment(env) {
  // Dashboard bindings may be JSON numbers. Container environment values must be strings.
  const result = {}
  for (const name of names) {
    const value = env[name]
    if (typeof value === 'string' && value) result[name] = value
    if ((name === 'AREX_CONCURRENCY' || name.startsWith('AREX_DATA')) &&
        Number.isSafeInteger(value) && value > 0) result[name] = String(value)
  }
  return result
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
  if (new URL(request.url).pathname === '/api/v1/health') {
    response.headers.set('X-AREX-Worker-Protocol', 'import-v2')
  }
  response.headers.set('Cache-Control', 'private, no-store, no-transform')
  console.log(JSON.stringify({ status: response.status, headersMs: Date.now() - start }))
  return response
}
