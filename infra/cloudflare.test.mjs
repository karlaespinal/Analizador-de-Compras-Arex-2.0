import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import test from 'node:test'

const panel = {
  AREX_CONCURRENCY: '23',
  AREX_DATA_CACHE_MIB: '512',
  AREX_DATA_USER_MIB: '128',
  AREX_DATA_COMPANY_MIB: '256',
  AREX_DATA_IDLE_MINUTES: '20',
  SUPABASE_URL: 'https://example.invalid',
  SUPABASE_ANON_KEY: 'sb_publishable_' + 'test',
}

test('Wrangler preserves dashboard variables without redeclaring them', () => {
  const config = JSON.parse(readFileSync(new URL('../wrangler.jsonc', import.meta.url), 'utf8'))
  assert.equal(config.keep_vars, true)
  for (const name of Object.keys(panel)) assert.ok(!(name in (config.vars ?? {})))
})

test('Worker starts Docker with Supabase settings and no global provider keys', async () => {
  // Substitute only the runtime base class. Exercise the actual ready() method.
  const hooks = registerHooks({
    resolve(name, context, next) {
      if (name === 'cloudflare:workers') {
        return {shortCircuit: true, url: 'data:text/javascript,export class DurableObject {}'}
      }
      return next(name, context)
    },
  })
  try {
    const { ArexContainer } = await import('./worker.js')
    let options
    const container = {
      running: false,
      images: { arex: 'local' },
      start(value) { options = value },
      async setInactivityTimeout() {},
      getTcpPort(port) {
        assert.equal(port, 8080)
        return { fetch: async () => new Response('ok') }
      },
    }
    const env = { ...panel, AREX_CONCURRENCY: 23, AREX_DATA_CACHE_MIB: 512, GEMINI_API_KEY: 'excluded', GOOGLE_API_KEY: 'excluded',
      ANTHROPIC_API_KEY: 'excluded', OPENAI_API_KEY: 'excluded', SUPABASE_SERVICE_ROLE_KEY: 'excluded' }
    await ArexContainer.prototype.ready.call({env}, container)
    assert.deepEqual(options.env, panel)
  } finally {
    hooks.deregister()
  }
})
