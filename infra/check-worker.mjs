// Read-only. Only the version ID, known binding checks and evidence of a single rollout leave this process.
import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'

const env = { ...process.env, WRANGLER_SEND_METRICS: 'false', WRANGLER_HIDE_BANNER: 'true', NO_COLOR: '1' }
if (process.argv.includes('--oauth')) {
  for (const name of ['CLOUDFLARE_API_TOKEN', 'CF_API_TOKEN', 'CLOUDFLARE_API_KEY', 'CF_API_KEY',
    'CLOUDFLARE_EMAIL', 'CF_EMAIL']) delete env[name]
}

function query(...args) {
  const raw = execFileSync(process.execPath, ['node_modules/wrangler/bin/wrangler.js', ...args],
    { env, stdio: ['ignore', 'pipe', 'pipe'], timeout: 45000, encoding: 'utf8' })
  return JSON.parse(raw)
}

function check() {
  const config = JSON.parse(readFileSync('wrangler.jsonc', 'utf8'))
  if (env.CLOUDFLARE_API_BASE_URL || config.name !== 'arex-analytics-test' ||
      config.keep_vars !== true || config.vars.AREX_GOOGLE_CONNECTOR_ENABLED !== 'false') return false
  const secrets = query('secret', 'list', '--format', 'json')
  const deployments = query('deployments', 'list', '--json')
  const active = deployments.sort((a, b) => Date.parse(b.created_on) - Date.parse(a.created_on))[0]
  if (active.versions.length !== 1 || active.versions[0].percentage !== 100) return false
  const id = active.versions[0].version_id
  if (!/^[0-9a-f-]{36}$/.test(id)) return false
  const version = query('versions', 'view', id, '--json')
  const bindings = new Map(version.resources.bindings.map(b => [b.name, b]))
  const required = { AREX: 'durable_object_namespace', SPACE_BUCKET: 'r2_bucket',
    AREX_AGENT_DATABASE_URL: 'secret_text', AREX_AGENT_REQUIRE_DATABASE: 'secret_text',
    SUPABASE_URL: 'plain_text', SUPABASE_ANON_KEY: 'plain_text' }
  if (Object.entries(required).some(([name, type]) => bindings.get(name)?.type !== type) ||
      bindings.get('SPACE_BUCKET').bucket_name !== 'arex-data-storage' ||
      !secrets.some(entry => entry.name === 'AREX_AGENT_DATABASE_URL') ||
      secrets.some(entry => Object.hasOwn(config.vars, entry.name))) return false
  const flag = bindings.get('AREX_GOOGLE_CONNECTOR_ENABLED')
  if (flag && (flag.type !== 'plain_text' || flag.text !== 'false')) return false
  if (config.vars.AREX_GOOGLE_OWNER_PILOT === 'true') {
    if (flag?.text !== 'false' || bindings.get('AREX_GOOGLE_OWNER_PILOT')?.text !== 'true') return false
    for (const name of ['GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET', 'GOOGLE_PICKER_API_KEY', 'AREX_CONNECTOR_ENCRYPTION_KEYS']) {
      if (bindings.get(name)?.type !== 'secret_text' || !secrets.some(entry => entry.name === name)) return false
    }
  }
  console.log('Metadatos y bindings verificados. Worker activo al 100 %')
  console.log(id)
  return true
}

try {
  if (!check()) throw new Error()
} catch {
  console.error('No se confirmó el Worker o sus enlaces. Revisa el perfil, permisos de lectura, versiones y configuración.')
  process.exitCode = 1
}
