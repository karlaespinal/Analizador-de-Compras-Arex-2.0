import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { checkHistory } from './release-schema.mjs'

const files = readdirSync('supabase/migrations').filter(f => f.endsWith('.sql')).sort()
const sql = readFileSync('supabase/migrations/20261230000300_data_connectors.sql', 'utf8')
const config = JSON.parse(readFileSync('wrangler.jsonc', 'utf8'))
const all = files.map(f => ({ local: f.slice(0, 14), remote: f.slice(0, 14) }))
const pending = all.map(m => m.local === '20261230000300' ? { ...m, remote: '' } : m)

test('the initial release only defers the reviewed connector migration while off', () => {
  assert.equal(config.vars.AREX_GOOGLE_CONNECTOR_ENABLED, 'false')
  assert.equal(checkHistory(all, files, config, sql), 'current')
  assert.equal(checkHistory(pending, files, {vars:{AREX_GOOGLE_CONNECTOR_ENABLED:'false'}}, sql), 'google-disabled')
  assert.throws(() => checkHistory(pending, files, {vars:{AREX_GOOGLE_CONNECTOR_ENABLED:'false', AREX_GOOGLE_OWNER_PILOT:'true'}}, sql))
  for (const flag of ['true', false, undefined]) {
    assert.throws(() => checkHistory(pending, files, { vars: { AREX_GOOGLE_CONNECTOR_ENABLED: flag } }, sql))
  }
  assert.throws(() => checkHistory(pending, files, config, sql + 'changed'))
  for (const rows of [all.slice(1), [...pending, {remote:'999'}],
    [{ ...all[0], remote: '' }, ...pending.slice(1)], [...all.slice(0,-1), { ...all.at(-1), remote: 'other' }],
    [{ ...all[0], remote: '' }, ...all.slice(1)]]) {
    assert.throws(() => checkHistory(rows, files, config, sql))
  }
})
