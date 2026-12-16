import assert from 'node:assert/strict'
import test from 'node:test'
import { environment, proxy } from './proxy.js'

test('only allowlisted strings reach the container', () => {
  assert.deepEqual(environment({SUPABASE_URL:'ok', SUPABASE_SERVICE_ROLE_KEY:'private',
    AREX:{}, AREX_CORS_ORIGINS:'*'}), {SUPABASE_URL:'ok'})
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
