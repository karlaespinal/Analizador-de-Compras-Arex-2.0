// Windows-only adapter. Keep the same Worker and Durable Object, replace the
// Containers runtime by a pre-started Docker server bound to loopback.
import { ArexContainer } from './worker.js'
export { default } from './worker.js'

export class LocalArex extends ArexContainer {
  get runtime() {
    return {
      running: true,
      images: { arex: 'local' },
      async inspect() { return { image: 'local' } },
      async setInactivityTimeout() {},
      getTcpPort(port) {
        if (port !== 8080) throw new Error('Unexpected port')
        return {
          fetch(input, init) {
            const request = new Request(input, init)
            const url = new URL(request.url)
            url.host = '127.0.0.1:18080'
            return fetch(new Request(url, request), { redirect: 'manual' })
          },
        }
      },
    }
  }
}
