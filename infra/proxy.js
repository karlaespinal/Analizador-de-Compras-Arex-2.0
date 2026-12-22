export const singleton = 'arex-singleton'

const names = [
  'SUPABASE_URL', 'SUPABASE_ANON_KEY',
  'AREX_DB_ENDPOINT_ALLOWLIST', 'AREX_AGENT_DATABASE_URL', 'AREX_AGENT_REQUIRE_DATABASE',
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

export function replicaNames(env) {
  const count = Number(env.AREX_REPLICAS ?? 1)
  if (!Number.isInteger(count) || count < 1 || count > 16 || (count > 1 && !env.AREX_AGENT_DATABASE_URL?.trim())) {
    throw new Error('Configuración de réplicas inválida')
  }
  return Array.from({length: count}, (_, index) => index ? 'arex-replica-' + index : singleton)
}

// Solo afinidad de transporte. Cada solicitud sigue autenticándose en FastAPI con Supabase.
export async function routeReplica(request, env) {
  const names = replicaNames(env)
  if (names.length === 1) return singleton
  const header = request.headers.get('authorization') ?? ''
  const token = /^Bearer [\w-]+\.([\w-]{1,16384})\.[\w-]+$/i.exec(header)
  if (!token) return singleton
  let subject
  try {
    subject = JSON.parse(atob(token[1].replaceAll('-', '+').replaceAll('_', '/'))).sub
  } catch { return singleton }
  if (typeof subject !== 'string' || !/^[a-f0-9-]{36}$/i.test(subject)) return singleton
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(subject.toLowerCase()))
  return names[new DataView(digest).getUint32(0) % names.length]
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
    const instance = env.AREX.getByName(await routeReplica(request, env))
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
