import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import test from 'node:test'

const hooks = registerHooks({
  resolve(name, context, next) {
    if (name === 'cloudflare:workers') {
      return { shortCircuit: true, url: 'data:text/javascript,export class DurableObject {}' }
    }
    return next(name, context)
  },
})
const { ArexContainer } = await import('./worker.js')
hooks.deregister()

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

function makeStorage(values = new Map()) {
  return {
    values,
    async get(key) { return values.get(key) },
    async put(key, value) { values.set(key, value) },
    async delete(key) { values.delete(key) },
  }
}

function makeContainer({ desired = 'image-v1', running = false, current = desired, healthy = () => true,
  failStart = () => false, healthError = null } = {}) {
  const state = {
    running,
    current,
    starts: [],
    startOptions: [],
    signals: [],
    destroys: [],
    healthChecks: 0,
    requests: 0,
    inspectCalls: 0,
    inactivityTimeout: null,
  }
  const container = {
    state,
    images: { arex: desired },
    get running() { return state.running },
    async inspect() {
      state.inspectCalls++
      return state.running ? { image: state.current } : null
    },
    async start(options) {
      const { image } = options
      state.starts.push(image)
      state.startOptions.push(options)
      const failure = failStart(image)
      if (failure) throw failure instanceof Error ? failure : new Error('simulated image startup error')
      state.current = image
      state.running = true
    },
    async signal(signal) {
      state.signals.push(signal)
      state.running = false
    },
    monitor() { return Promise.resolve() },
    async destroy(reason) {
      state.destroys.push(reason)
      state.running = false
    },
    async setInactivityTimeout(milliseconds) {
      if (!state.running) throw new Error('The container has not been started')
      state.inactivityTimeout = milliseconds
    },
    getTcpPort(port) {
      assert.equal(port, 8080)
      return {
        async fetch(input) {
          const url = input instanceof Request ? new URL(input.url) : new URL(input)
          if (url.pathname === '/api/v1/health') {
            state.healthChecks++
            if (healthError) throw healthError
            return new Response('healthy', { status: healthy(state.current) ? 200 : 503 })
          }
          state.requests++
          return new Response(state.current)
        },
      }
    },
  }
  return container
}

function makeInstance(container, storage = makeStorage()) {
  const namespace = { idFromName: name => ({ name }) }
  const instance = Object.create(ArexContainer.prototype)
  instance.env = {
    ...panel,
    AREX: namespace,
    GEMINI_API_KEY: 'excluded',
    GOOGLE_API_KEY: 'excluded',
    ANTHROPIC_API_KEY: 'excluded',
    OPENAI_API_KEY: 'excluded',
    SUPABASE_SERVICE_ROLE_KEY: 'excluded',
  }
  instance.ctx = {
    container,
    storage,
    id: { equals: other => other?.name === 'arex-singleton' },
  }
  instance.healthTimeoutMs = 10
  instance.healthPollMs = 1
  return instance
}

function request(path = '/api/v1/health') {
  return new Request(`https://arex.example${path}`)
}

test('a stopped container starts the desired image and verifies health', async () => {
  const container = makeContainer({ desired: 'image-v1' })
  const instance = makeInstance(container)
  const response = await instance.fetch(request())

  assert.equal(response.status, 200)
  assert.deepEqual(container.state.starts, ['image-v1'])
  assert.ok(container.state.healthChecks >= 1)
  assert.equal(container.state.inactivityTimeout, 30 * 60 * 1000)
  assert.deepEqual(container.state.signals, [])
})

test('health timeout logs the final HTTP status without response body', async () => {
  const container = makeContainer({ healthy: () => false })
  const instance = makeInstance(container)
  const logged = []
  const originalConsoleError = console.error
  console.error = (...args) => logged.push(args)

  try {
    await assert.rejects(instance.fetch(request()), /Startup timeout/)
  } finally {
    console.error = originalConsoleError
  }

  const diagnostic = logged.find(([message]) => message === 'AREX container health check timed out')
  assert.ok(diagnostic)
  assert.equal(diagnostic[1].stage, 'container_health')
  assert.ok(diagnostic[1].attempts >= 1)
  assert.equal(diagnostic[1].last_status, 503)
  assert.equal(diagnostic[1].last_error_name, null)
  assert.ok(!JSON.stringify(diagnostic).includes('healthy'))
})

test('health timeout logs only the error class when the probe cannot connect', async () => {
  const healthError = new Error('sensitive internal connection detail')
  const container = makeContainer({ healthError })
  const instance = makeInstance(container)
  const logged = []
  const originalConsoleError = console.error
  console.error = (...args) => logged.push(args)

  try {
    await assert.rejects(instance.fetch(request()), /Startup timeout/)
  } finally {
    console.error = originalConsoleError
  }

  const diagnostic = logged.find(([message]) => message === 'AREX container health check timed out')
  assert.ok(diagnostic)
  assert.equal(diagnostic[1].last_status, null)
  assert.equal(diagnostic[1].last_error_name, 'Error')
  assert.ok(!JSON.stringify(diagnostic).includes(healthError.message))
})

test('concurrent cold-start requests start one container and share readiness', async () => {
  const container = makeContainer({ desired: 'image-v1' })
  let markStartEntered
  let finishStart
  const startEntered = new Promise(resolve => { markStartEntered = resolve })
  const startGate = new Promise(resolve => { finishStart = resolve })
  container.start = async options => {
    container.state.starts.push(options.image)
    container.state.startOptions.push(options)
    markStartEntered()
    await startGate
    container.state.current = options.image
    container.state.running = true
  }
  const instance = makeInstance(container)

  const first = instance.fetch(request('/first'))
  await startEntered
  const second = instance.fetch(request('/second'))
  finishStart()
  const responses = await Promise.all([first, second])

  assert.deepEqual(responses.map(response => response.status), [200, 200])
  assert.deepEqual(container.state.starts, ['image-v1'])
  assert.ok(container.state.healthChecks >= 1)
  assert.equal(container.state.inactivityTimeout, 30 * 60 * 1000)
  assert.equal(container.state.requests, 2)
})

test('an active container on the desired image is reused across requests', async () => {
  const container = makeContainer({ desired: 'image-v1', running: true })
  const instance = makeInstance(container)

  await instance.fetch(request('/first'))
  await instance.fetch(request('/second'))

  assert.deepEqual(container.state.starts, [])
  assert.equal(container.state.inspectCalls, 1)
  assert.equal(container.state.requests, 2)
  assert.deepEqual(container.state.signals, [])
})

test('a container stopped by inactivity starts again on the next request', async () => {
  const container = makeContainer({ desired: 'image-v1', running: true })
  const instance = makeInstance(container)

  assert.equal((await instance.fetch(request('/before-idle'))).status, 200)
  container.state.running = false
  assert.equal((await instance.fetch(request('/after-idle'))).status, 200)

  assert.deepEqual(container.state.starts, ['image-v1'])
  assert.equal(container.state.inactivityTimeout, 30 * 60 * 1000)
  assert.equal(container.state.requests, 2)
})

test('a confirmed image change drains the old container before starting the new one', async () => {
  const container = makeContainer({ desired: 'image-v2', running: true, current: 'image-v1' })
  const instance = makeInstance(container)
  const response = await instance.fetch(request())

  assert.equal(response.status, 200)
  assert.deepEqual(container.state.signals, [15])
  assert.deepEqual(container.state.starts, ['image-v2'])
  assert.deepEqual(container.state.destroys, [])
  assert.equal(container.state.current, 'image-v2')
})

test('concurrent requests share one image rotation and wait for its completion', async () => {
  const container = makeContainer({ desired: 'image-v2', running: true, current: 'image-v1' })
  let signalStarted
  let finishMonitor
  const signaled = new Promise(resolve => { signalStarted = resolve })
  const monitor = new Promise(resolve => { finishMonitor = resolve })
  container.signal = async signal => {
    container.state.signals.push(signal)
    signalStarted()
  }
  container.monitor = () => monitor
  const instance = makeInstance(container)

  const first = instance.fetch(request('/first'))
  await signaled
  const second = instance.fetch(request('/second'))
  await Promise.resolve()
  assert.deepEqual(container.state.starts, [])
  assert.equal(container.state.requests, 0)

  container.state.running = false
  finishMonitor()
  const responses = await Promise.all([first, second])

  assert.deepEqual(responses.map(response => response.status), [200, 200])
  assert.deepEqual(container.state.signals, [15])
  assert.deepEqual(container.state.starts, ['image-v2'])
  assert.equal(container.state.requests, 2)
})

test('an unhealthy new image rolls back once and persists the failed image marker', async () => {
  const storage = makeStorage()
  const container = makeContainer({
    desired: 'image-v2',
    running: true,
    current: 'image-v1',
    healthy: image => image !== 'image-v2',
  })
  const instance = makeInstance(container, storage)

  const first = await instance.fetch(request('/version'))
  assert.equal(await first.text(), 'image-v1')
  assert.deepEqual(container.state.starts, ['image-v2', 'image-v1'])
  assert.equal(container.state.destroys.length, 1)

  const restartedObject = makeInstance(container, storage)
  const second = await restartedObject.fetch(request('/version'))
  assert.equal(await second.text(), 'image-v1')
  assert.deepEqual(container.state.starts, ['image-v2', 'image-v1'])

  container.images.arex = 'image-v3'
  const third = await makeInstance(container, storage).fetch(request('/version'))
  assert.equal(await third.text(), 'image-v3')
  assert.equal(storage.values.size, 0)

  container.images.arex = 'image-v2'
  const rollback = await makeInstance(container, storage).fetch(request('/version'))
  assert.equal(await rollback.text(), 'image-v3')
  assert.deepEqual(container.state.starts, ['image-v2', 'image-v1', 'image-v3', 'image-v2', 'image-v3'])
})

test('a failed cold start retries the deployed image after a persisted no-fallback failure', async () => {
  const storage = makeStorage()
  let shouldFail = true
  const container = makeContainer({ desired: 'image-v1', failStart: () => shouldFail })
  const firstInstance = makeInstance(container, storage)

  await assert.rejects(firstInstance.fetch(request()), /simulated image startup error/)
  assert.deepEqual(storage.values.get('arex-container-image-rollout'), {
    image: 'image-v1',
    fallbackImage: null,
  })

  shouldFail = false
  const recovered = await makeInstance(container, storage).fetch(request('/after-recovery'))
  assert.equal(recovered.status, 200)
  assert.equal(await recovered.text(), 'image-v1')
  assert.deepEqual(container.state.starts, ['image-v1', 'image-v1'])
  assert.equal(storage.values.size, 0)
})

test('a legacy no-fallback failure marker does not block a corrected cold start', async () => {
  const storage = makeStorage(new Map([
    ['arex-container-image-rollout', { image: 'image-v1', fallbackImage: null }],
  ]))
  const container = makeContainer({ desired: 'image-v1' })

  const response = await makeInstance(container, storage).fetch(request('/corrected-deployment'))
  assert.equal(response.status, 200)
  assert.deepEqual(container.state.starts, ['image-v1'])
  assert.equal(storage.values.size, 0)
})

test('a failed rollback preserves the original desired-image error', async () => {
  const storage = makeStorage()
  const container = makeContainer({
    desired: 'image-v2',
    running: true,
    current: 'image-v1',
    failStart: image => image === 'image-v2'
      ? new Error('desired image initialization failed')
      : new Error('fallback image initialization failed'),
  })
  const logged = []
  const originalConsoleError = console.error
  console.error = (...args) => logged.push(args)
  try {
    await assert.rejects(
      makeInstance(container, storage).fetch(request()),
      error => error.message === 'desired image initialization failed',
    )
  } finally {
    console.error = originalConsoleError
  }

  assert.deepEqual(container.state.starts, ['image-v2', 'image-v1'])
  const rollbackLog = logged.find(([, details]) => details?.stage === 'rollback_start')
  assert.equal(rollbackLog[1].error.message, 'desired image initialization failed')
  assert.equal(rollbackLog[1].rollback_error.message, 'fallback image initialization failed')
})

test('failure-state persistence cannot replace the original image-start error', async () => {
  const storage = makeStorage()
  storage.put = async () => { throw new Error('durable storage unavailable') }
  const container = makeContainer({
    desired: 'image-v1',
    failStart: () => new Error('original image initialization failed'),
  })
  const logged = []
  const originalConsoleError = console.error
  console.error = (...args) => logged.push(args)
  try {
    await assert.rejects(
      makeInstance(container, storage).fetch(request()),
      error => error.message === 'original image initialization failed',
    )
  } finally {
    console.error = originalConsoleError
  }

  assert.ok(logged.some(([, details]) => details?.stage === 'persist_failure_state'))
})

test('Worker starts with public Supabase settings and excludes global provider keys', async () => {
  const container = makeContainer({ desired: 'image-v1' })
  const instance = makeInstance(container)

  await instance.fetch(request())

  assert.deepEqual(container.state.starts, ['image-v1'])
  assert.deepEqual(container.state.startOptions[0].env, panel)
})

test('cold start obtains the port only after start', async () => {
  const container = makeContainer()
  const getPort = container.getTcpPort.bind(container)
  container.getTcpPort = port => {
    assert.ok(container.running, 'requested a port before starting the container')
    return getPort(port)
  }

  const response = await makeInstance(container).fetch(request())
  assert.equal(response.status, 200)
  assert.deepEqual(container.state.starts, ['image-v1'])
})

test('a failed port is reacquired without restarting or replaying business traffic', async () => {
  const container = makeContainer({ running: true })
  const getPort = container.getTcpPort.bind(container)
  let lookups = 0
  container.getTcpPort = port => {
    if (++lookups === 1) return { async fetch() { throw new Error('failed tunnel') } }
    return getPort(port)
  }

  const instance = makeInstance(container)
  instance.healthTimeoutMs = 500
  const response = await instance.fetch(request('/example'))
  assert.equal(response.status, 200)
  assert.equal(lookups, 2)
  assert.equal(container.state.starts.length, 0)
  assert.equal(container.state.requests, 1)
})

test('rotation binds the port to the new generation', async () => {
  const container = makeContainer({ running: true, current: 'old' })
  const getPort = container.getTcpPort.bind(container)
  container.getTcpPort = port => {
    const generation = container.state.starts.length
    const handle = getPort(port)
    return {
      async fetch(...args) {
        if (container.state.starts.length !== generation) throw new Error('stale port')
        return handle.fetch(...args)
      },
    }
  }

  const response = await makeInstance(container).fetch(request('/example'))
  assert.equal(await response.text(), 'image-v1')
  assert.deepEqual(container.state.starts, ['image-v1'])
})
