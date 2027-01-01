import { execFileSync } from 'node:child_process'
import { readdirSync, readFileSync } from 'node:fs'
import { checkHistory } from './release-schema.mjs'

const cli = 'node_modules/supabase/dist/supabase.js'
const options = { encoding: 'utf8', timeout: 60000, stdio: ['ignore', 'pipe', 'inherit'] }
const migrations = JSON.parse(execFileSync(process.execPath,
  [cli, 'migration', 'list', '--linked', '--output-format', 'json'], options)).migrations
const files = readdirSync('supabase/migrations').filter(file => file.endsWith('.sql'))
const config = JSON.parse(readFileSync('wrangler.jsonc', 'utf8'))
const state = checkHistory(migrations, files, config,
  readFileSync('supabase/migrations/20261230000300_data_connectors.sql', 'utf8'))
const python = process.env.AREX_PYTHON || (process.platform === 'win32' ? 'py' : 'python3')
execFileSync(python, ['-B', '-m', 'infra.check_space'], { stdio: 'inherit', timeout: 30000 })
if (config.vars?.AREX_GOOGLE_CONNECTOR_ENABLED !== 'false' || config.vars?.AREX_GOOGLE_OWNER_PILOT === 'true') {
  execFileSync(python, ['-B', '-m', 'infra.check_space', '--connectors'], { stdio: 'inherit', timeout: 30000 })
}
console.log(state === 'current' ? `Supabase al día. ${files.length} migraciones verificadas.` :
  'Compatible solo con Google deshabilitado. Queda pendiente 20261230000300.')
