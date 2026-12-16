import assert from 'node:assert/strict'

const base = process.argv[2] || 'http://127.0.0.1:8787'
assert.match(base, /^http:\/\/127\.0\.0\.1:(8787|18080)$/)
const deadline = Date.now() + 60000
while (Date.now() < deadline) {
  try {
    const result = await fetch(base + "/api/v1/health", {signal: AbortSignal.timeout(4000)})
    await result.text()
    if (result.ok) break
  } catch {
    // Docker may publish the port before Uvicorn is listening.
  }
  await new Promise(resolve => setTimeout(resolve, 1000))
}
for (const [path, pattern] of [
  ['/api/v1/health?probe=1', /"status":"ok"/],
  ['/js/modules/data-lineal.js', /import_id:/],
  ['/', /id="app"/],
  ['/css/base/base.css', /\{/],
  ['/js/core/app.js', /import/],
  ['/config.js', /window\.AREX_CONFIG/],
  ['/favicon.ico', null],
]) {
  const response = await fetch(base + path, {signal: AbortSignal.timeout(65000)})
  assert.equal(response.status, 200, path)
  if (path.startsWith('/api/v1/health')) assert.equal(response.headers.get('x-arex-data-protocol'), 'import-v2')
  if (base.endsWith(':8787') && path.startsWith('/api/v1/health')) {
    assert.equal(response.headers.get('x-arex-worker-protocol'), 'import-v2')
  }
  if (base.endsWith(':8787')) assert.match(response.headers.get('cache-control'), /private, no-store/)
  const text = await response.text()
  if (pattern) assert.ok(pattern.test(text), path)
  if (path === '/config.js') assert.ok(!/8010|service_role|sb_secret_|GEMINI_API_KEY/.test(text))
  console.log(response.status, path)
}
const stream = await fetch(base + '/api/v1/arex/chat/stream', {
  method: 'POST', body: JSON.stringify({message: 'Prueba', history: []}),
  headers: {'Content-Type': 'application/json', Origin: 'https://example.invalid'},
})
assert.equal(stream.status, 401)
assert.equal(stream.headers.has('access-control-allow-origin'), false)
console.log('401 SSE, CORS OK')
