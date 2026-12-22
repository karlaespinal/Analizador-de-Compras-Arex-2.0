import { DurableObject } from 'cloudflare:workers'
import { environment, proxy, replicaNames } from './proxy.js'

export class ArexContainer extends DurableObject {
  get runtime() { return this.ctx.container }

  async ready(container) {
    if (!container.running) {
      container.start({
        image: container.images.arex,
        instance: 'standard-2',
        env: environment(this.env),
        enableInternet: true,
      })
    }
    await container.setInactivityTimeout(30 * 60 * 1000)
    const port = container.getTcpPort(8080)
    const deadline = Date.now() + 60000
    while (Date.now() < deadline) {
      try {
        const result = await port.fetch('http://container/api/v1/health', {
          signal: AbortSignal.timeout(3000),
        })
        await result.arrayBuffer()
        if (result.ok) return port
      } catch {
        // Only the readiness probe may be retried, never a business request.
      }
      await new Promise(resolve => setTimeout(resolve, 500))
    }
    throw new Error('Startup timeout')
  }

  async fetch(request) {
    if (!replicaNames(this.env).some(name => this.ctx.id.equals(this.env.AREX.idFromName(name)))) {
      return new Response(null, { status: 403 })
    }
    const container = this.runtime
    if (!container.running) this.activePort = null
    if (!this.activePort && !this.starting) {
      this.starting = this.ready(container).finally(() => { this.starting = null })
    }
    const port = this.activePort ?? await this.starting
    this.activePort = port
    const url = new URL(request.url)
    url.protocol = 'http:'
    try {
      return await port.fetch(new Request(url, request))
    } catch {
      this.activePort = null
      return new Response(null, { status: 503 })
    }
  }
}

export default { fetch: proxy }
