import { DurableObject, WorkerEntrypoint } from 'cloudflare:workers'
import { environment, googleCallback, proxy, replicaNames } from './proxy.js'

const IMAGE_ROLLOUT_KEY = 'arex-container-image-rollout'
const SIGTERM = 15
const DRAIN_TIMEOUT_MS = 15 * 60 * 1000
const INACTIVITY_TIMEOUT_MS = 30 * 60 * 1000
const HEALTH_TIMEOUT_MS = 60000
const HEALTH_POLL_MS = 500

function errorSummary(error) {
  const name = typeof error?.name === 'string' ? error.name : 'Error'
  const message = typeof error?.message === 'string' ? error.message : String(error)
  return { name: name.slice(0, 80), message: message.slice(0, 500) }
}

function logRolloutFailure(stage, error, rollbackError = null) {
  console.error('AREX container image rollout failed', {
    stage,
    error: errorSummary(error),
    ...(rollbackError ? { rollback_error: errorSummary(rollbackError) } : {}),
  })
}

// Private loopback service for the container. Never routed by the public fetch handler.
export class SpaceBucket extends WorkerEntrypoint {
  async fetch(request) {
    const token = this.ctx.props?.token
    if (!token || request.headers.get('X-Arex-Storage') !== token) return new Response(null, {status: 403})
    const key = new URL(request.url).pathname.slice(1)
    if (!/^workspace\/v1\/[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\.(table|original)$/.test(key)) {
      return new Response(null, {status: 400})
    }
    const bucket = this.env.SPACE_BUCKET
    switch (request.method) {
      case 'PUT': {
        const written = await bucket.put(key, request.body, {onlyIf: {etagDoesNotMatch: '*'}})
        return new Response(null, {status: written ? 201 : 409})
      }
      case 'GET': {
        const object = await bucket.get(key)
        return new Response(object?.body ?? null, {status: object ? 200 : 404})
      }
      case 'HEAD':
        return new Response(null, {status: await bucket.head(key) ? 200 : 404, headers: {'X-Arex-Store': 'v1'}})
      case 'DELETE':
        await bucket.delete(key)
        return new Response(null, {status: 204})
      default:
        return new Response(null, {status: 405})
    }
  }
}

export class ArexContainer extends DurableObject {
  get runtime() { return this.ctx.container }

  async ready(container) {
    const image = container.images.arex

    const rollout = await this.ctx.storage.get(IMAGE_ROLLOUT_KEY)
    const info = container.running ? await container.inspect() : null
    const runningImage = info?.image || null
    if (container.running) await container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS)

    if (container.running && runningImage === image) {
      this.activePort = await this.waitForHealth(container)
      this.activeImage = image
      this.failedImage = null
      if (rollout) await this.clearRolloutState()
      return this.activePort
    }

    if (rollout?.image === image) {
      this.failedImage = image
      if (container.running && !runningImage) {
        this.activePort = await this.waitForHealth(container)
        this.activeImage = null
        return this.activePort
      }
      if (container.running && !rollout.fallbackImage) {
        this.activePort = await this.waitForHealth(container)
        this.activeImage = runningImage
        return this.activePort
      }
      if (container.running && runningImage === rollout.fallbackImage) {
        this.activePort = await this.waitForHealth(container)
        this.activeImage = runningImage
        return this.activePort
      }
      if (rollout.fallbackImage) {
        if (container.running) await this.stopForImageChange(container)
        this.activePort = null
        this.activeImage = null
        return this.startImage(container, rollout.fallbackImage)
      }
      await this.clearRolloutState()
      this.failedImage = null
    }

    const previousImage = runningImage && runningImage !== image ? runningImage : null
    if (container.running && previousImage) {
      await this.stopForImageChange(container)
      this.activePort = null
      this.activeImage = null
    } else if (container.running) {
      // If the runtime cannot identify the image, keep the healthy instance rather than restart blindly.
      this.activePort = await this.waitForHealth(container)
      this.activeImage = null
      return this.activePort
    }

    try {
      return await this.startImage(container, image)
    } catch (error) {
      this.failedImage = image
      try {
        await this.ctx.storage.put(IMAGE_ROLLOUT_KEY, { image, fallbackImage: previousImage })
      } catch (storageError) {
        logRolloutFailure('persist_failure_state', storageError)
      }
      if (container.running) {
        try {
          await container.destroy('AREX image failed its health check')
        } catch (cleanupError) {
          logRolloutFailure('cleanup_failed_image', cleanupError)
        }
      }
      this.activePort = null
      this.activeImage = null
      if (!previousImage) {
        logRolloutFailure('desired_image_start', error)
        throw error
      }
      try {
        return await this.startImage(container, previousImage)
      } catch (rollbackError) {
        logRolloutFailure('rollback_start', error, rollbackError)
        if (container.running) {
          try {
            await container.destroy('AREX rollback image failed its health check')
          } catch (cleanupError) {
            logRolloutFailure('cleanup_failed_rollback', cleanupError)
          }
        }
        throw error
      }
    }
  }

  async startImage(container, image) {
    const env = environment(this.env)
    if (this.env.SPACE_BUCKET) {
      const token = crypto.randomUUID()
      await container.interceptOutboundHttp('space.internal', this.ctx.exports.SpaceBucket({ props: { token } }))
      env.AREX_SPACE_STORE = 'binding'
      env.AREX_SPACE_TOKEN = token
    }
    await container.start({
      image,
      instance: 'standard-2',
      env,
      enableInternet: true,
    })
    await container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS)
    this.activePort = await this.waitForHealth(container)
    this.activeImage = image
    if (image === container.images.arex) {
      this.failedImage = null
      await this.clearRolloutState()
    }
    return this.activePort
  }

  async clearRolloutState() {
    try {
      await this.ctx.storage.delete(IMAGE_ROLLOUT_KEY)
    } catch (error) {
      logRolloutFailure('clear_failure_state', error)
    }
  }

  async stopForImageChange(container) {
    const stopped = container.monitor().then(() => {}, () => {})
    await container.signal(SIGTERM)
    if (container.running) {
      let timer
      try {
        await Promise.race([
          stopped,
          new Promise(resolve => { timer = setTimeout(resolve, this.drainTimeoutMs ?? DRAIN_TIMEOUT_MS) }),
        ])
      } finally {
        clearTimeout(timer)
      }
    }
    if (container.running) await container.destroy('AREX image update drain deadline reached')
  }

  async waitForHealth(container) {
    const startedAt = Date.now()
    const deadline = startedAt + (this.healthTimeoutMs ?? HEALTH_TIMEOUT_MS)
    let attempts = 0
    let lastStatus = null
    let lastErrorName = null
    while (Date.now() < deadline) {
      attempts++
      try {
        // A start or a failed tunnel can invalidate the previous port handle.
        const port = container.getTcpPort(8080)
        const result = await port.fetch('http://container/api/v1/health', {
          signal: AbortSignal.timeout(3000),
        })
        lastStatus = result.status
        lastErrorName = null
        await result.arrayBuffer()
        if (result.ok) return port
      } catch (error) {
        // Only the readiness probe may be retried, never a business request.
        lastErrorName = typeof error?.name === 'string' ? error.name.slice(0, 80) : 'Error'
      }
      await new Promise(resolve => setTimeout(resolve, this.healthPollMs ?? HEALTH_POLL_MS))
    }
    console.error('AREX container health check timed out', {
      stage: 'container_health',
      attempts,
      duration_ms: Date.now() - startedAt,
      last_status: lastStatus,
      last_error_name: lastErrorName,
    })
    throw new Error('Startup timeout')
  }

  async fetch(request) {
    if (!replicaNames(this.env).some(name => this.ctx.id.equals(this.env.AREX.idFromName(name)))) {
      return new Response(null, { status: 403 })
    }
    const container = this.runtime
    const image = container.images.arex
    let port
    if (this.starting) {
      port = await this.starting
    } else if (container.running && this.activePort &&
      (this.activeImage === image || this.failedImage === image)) {
      port = this.activePort
    } else {
      const starting = this.ready(container)
      this.starting = starting
      starting.then(
        () => { if (this.starting === starting) this.starting = null },
        () => { if (this.starting === starting) this.starting = null },
      )
      port = await starting
    }
    const url = new URL(request.url)
    // The private hop is HTTP. Only attest the exact public HTTPS callback.
    const callback = url.origin + url.pathname === googleCallback && request.method === 'GET'
    url.protocol = 'http:'
    try {
      const internal = new Request(url, request)
      internal.headers.delete('X-AREX-Google-Callback')
      if (callback) internal.headers.set('X-AREX-Google-Callback', 'https')
      return await port.fetch(internal)
    } catch {
      this.activePort = null
      return new Response(null, { status: 503 })
    }
  }
}

export default { fetch: proxy }
