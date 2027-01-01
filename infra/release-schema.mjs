import { createHash } from 'node:crypto'

const connector = '20261230000300_data_connectors.sql'
const expected = 'bbcc51429031e53bb766a83dbf2ee407f19312d9a13a68615133ebd0db0e811e'

// Accept only the reviewed, trailing connector delta for the disabled release.
export function checkHistory(history, files, config, sql) {
  const names = [...files].sort()
  const last = names.at(-1)
  const versions = names.map(name => name.split('_')[0])
  if (!history?.length || history.length !== names.length ||
      new Set(versions).size !== names.length ||
      history.some((m, i) => !/^\d{14}$/.test(m.local) || m.local !== versions[i])) {
    throw new Error('El inventario de Supabase no coincide con los archivos locales.')
  }
  const pending = history.filter(m => m.remote !== m.local)
  if (!pending.length) return 'current'
  if (config.vars?.AREX_GOOGLE_CONNECTOR_ENABLED !== 'false' || config.vars?.AREX_GOOGLE_OWNER_PILOT === 'true' ||
      pending.length !== 1 || pending[0] !== history.at(-1) || pending[0].remote !== '' ||
      last !== connector ||
      createHash('sha256').update(sql.replaceAll('\r\n', '\n')).digest('hex') !== expected) {
    throw new Error('Hay diferencias de esquema incompatibles con esta versión de AREX.')
  }
  return 'google-disabled'
}
