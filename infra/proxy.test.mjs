import assert from 'node:assert/strict'
import test from 'node:test'
import { environment, proxy } from './proxy.js'

test('Google bindings are withheld by default and require the full production profile', () => {
  const profile = {
    GOOGLE_PROJECT_NUMBER: '1019604073392', GOOGLE_CLIENT_ID: '1019604073392-test.apps.googleusercontent.com',
    GOOGLE_CLIENT_SECRET: 'test',
    GOOGLE_PICKER_API_KEY: 'test', AREX_CONNECTOR_ENCRYPTION_KEYS: 'test',
    GOOGLE_REDIRECT_URI: 'https://arexanalytics.com/api/v1/integrations/google/callback',
    AREX_GOOGLE_CONNECTOR_ENABLED: 'false', AREX_GOOGLE_OWNER_PILOT: 'true',
  }
  assert.deepEqual(environment(profile), profile)
  for (const key of Object.keys(profile)) {
    assert.deepEqual(environment({ ...profile, [key]: undefined }), {})
  }
  assert.deepEqual(environment({ ...profile, AREX_GOOGLE_CONNECTOR_ENABLED: 'true' }), {})
  assert.deepEqual(environment({ ...profile, AREX_GOOGLE_OWNER_PILOT: 'false' }), {})
  assert.deepEqual(environment({ ...profile, GOOGLE_REDIRECT_URI: 'http://localhost:8010' }), {})
  assert.deepEqual(environment({ ...profile, GOOGLE_PROJECT_NUMBER: '123' }), {})
  assert.deepEqual(environment({ ...profile, GOOGLE_PROJECT_NUMBER: '461995327043',
    GOOGLE_CLIENT_ID: '461995327043-lab.apps.googleusercontent.com' }), {})
  assert.deepEqual(environment({ ...profile, GOOGLE_PROJECT_NUMBER: '123456789013' }), {})
  assert.deepEqual(environment({ ...profile, GOOGLE_PROJECT_NUMBER: '123456789012',
    GOOGLE_CLIENT_ID: '123456789012-test.apps.googleusercontent.com' }), {})
})

test('only allowlisted strings reach the container', () => {
  assert.deepEqual(environment({SUPABASE_URL:'ok', SUPABASE_SERVICE_ROLE_KEY:'private',
    AREX_AGENT_DATABASE_URL:'postgresql://private', AREX_AGENT_REQUIRE_DATABASE:'1',
    AREX:{}, AREX_CORS_ORIGINS:'*'}), {
    SUPABASE_URL:'ok', AREX_AGENT_DATABASE_URL:'postgresql://private', AREX_AGENT_REQUIRE_DATABASE:'1',
  })
})

test('single target, multipart bytes, query, auth and incremental SSE', async () => {
  const url = 'https://example.org/api/v1/arex/chat/stream?q=a%20b&q=c'
  const headers = {authorization:'Bearer demo', 'cf-container-target-port':'1234',
    'content-type':'multipart/form-data; boundary=x'}
  const body = new Uint8Array([0, 13, 10, 255])
  const request = new Request(url, {method:'POST', headers, body})
  const { readable, writable } = new TransformStream()
  const writer = writable.getWriter()
  const result = await proxy(request, {AREX:{getByName(name) {
    assert.equal(name, 'arex-singleton')
    return {async fetch(received) {
      assert.equal(received.method, 'POST')
      assert.equal(received.url, url)
      assert.equal(received.headers.get('authorization'), headers.authorization)
      assert.equal(received.headers.get('content-type'), headers['content-type'])
      assert.equal(received.headers.has('cf-container-target-port'), false)
      assert.deepEqual(new Uint8Array(await received.arrayBuffer()), body)
      return new Response(readable, {status:202, headers:{'content-type':'text/event-stream'}})
    }}
  }}})
  assert.equal(result.status, 202)
  assert.equal(result.headers.get('content-type'), 'text/event-stream')
  assert.match(result.headers.get('cache-control'), /no-store/)
  const reader = result.body.getReader()
  for (const event of ['data: one\n\n', 'data: two\n\n']) {
    const write = writer.write(new TextEncoder().encode(event))
    assert.equal(new TextDecoder().decode((await reader.read()).value), event)
    await write
  }
  await writer.close()
})

test('health distinguishes the Worker from an older running container', async () => {
  const env = { AREX: { getByName: () => ({ fetch: async () => new Response('ok') }) } }
  const response = await proxy(new Request('https://example.org/api/v1/health'), env)
  assert.equal(response.headers.get('x-arex-worker-protocol'), 'import-v2')
  assert.equal(response.headers.has('x-arex-data-protocol'), false)
})

test('upstream errors do not leak details', async () => {
  const response = await proxy(new Request('https://example.org/'), {})
  assert.equal(response.status, 503)
  assert.match(response.headers.get('cache-control'), /no-store/)
})

test('replicas keep affinity on token refresh and require shared storage', async () => {
  const {routeReplica, replicaNames} = await import('./proxy.js')
  assert.throws(() => replicaNames({AREX_REPLICAS: 2}))
  const env = {AREX_REPLICAS: '4', AREX_AGENT_DATABASE_URL: 'local'}
  const request = (sub, exp) => new Request('https://local.invalid/api/v1/arex/history', {
    headers: { authorization: 'Bearer header.' + Buffer.from(JSON.stringify({sub, exp})).toString('base64url') + '.test' },
  })
  const destinations = new Set()
  for (let i = 0; i < 30; i++) {
    const sub = '00000000-0000-0000-0000-' + String(i).padStart(12, '0')
    const replica = await routeReplica(request(sub, 1), env)
    assert.equal(await routeReplica(request(sub, 2), env), replica)
    destinations.add(replica)
  }
  assert.equal(destinations.size, 4)
})
