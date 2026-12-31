import { getActiveCompanyId } from './active-company.js'
import { config } from '../core/config.js'

let onPrivacyPending

export function observePrivacyPending(handler) {
  onPrivacyPending = handler
}

const scopedRequests = new Set()
const responseScopes = new WeakMap()

function releaseScope(scope) {
  if (!scope) return
  scopedRequests.delete(scope)
  if (scope.parentSignal && scope.abortParent) {
    scope.parentSignal.removeEventListener('abort', scope.abortParent)
  }
}

function releaseResponse(response) {
  releaseScope(response && responseScopes.get(response))
}

if (typeof window !== 'undefined') {
  window.addEventListener('arex:active-company-changed', (event) => {
    const nextCompany = event.detail?.companyId ?? null
    for (const scope of scopedRequests) {
      if (scope.companyId !== nextCompany) scope.controller.abort()
    }
  })
}

function apiUrl(path) {
  if (!path.startsWith('/')) throw new Error('Las rutas de API deben ser absolutas al origen del backend.')
  return `${config.apiBaseUrl}${path}`
}

async function responseError(response) {
  let detail = `La API respondió con estado ${response.status}.`
  try {
    const body = await response.json()
    if (typeof body.detail === 'string' && body.detail.trim()) detail = body.detail
  } catch {
    // La respuesta puede no contener JSON; se conserva el error HTTP genérico.
  }
  const reference = response.headers.get('X-AREX-Request-ID')
  if (reference && response.status >= 400) detail += ` Referencia de solicitud: ${reference}`
  return Object.assign(new Error(detail), { status: response.status, reference })
}

function makeHeaders(token, headers, hasJsonBody, company = getActiveCompanyId()) {
  const result = new Headers(headers)
  if (hasJsonBody && !result.has('Content-Type')) result.set('Content-Type', 'application/json')
  if (token) {
    result.set('Authorization', `Bearer ${token}`)
    if (company) result.set('X-AREX-Company', company)
  }
  return result
}

async function fetchResponse(path, { method = 'GET', token, body, headers, signal, companyId, oauthCookie = false } = {}) {
  const hasBody = body !== undefined
  const selectedCompany = companyId === undefined ? getActiveCompanyId() : companyId
  const controller = new AbortController()
  const scope = token && selectedCompany ? { companyId: selectedCompany, controller, parentSignal: signal } : null
  if (scope) {
    scope.abortParent = () => controller.abort()
    if (signal?.aborted) controller.abort()
    else signal?.addEventListener('abort', scope.abortParent, { once: true })
    scopedRequests.add(scope)
  }
  try {
    const response = await fetch(apiUrl(path), {
      method,
      headers: makeHeaders(token, headers, hasBody && !(body instanceof FormData), selectedCompany),
      body: hasBody ? (body instanceof FormData ? body : JSON.stringify(body)) : undefined,
      credentials: oauthCookie ? 'same-origin' : 'omit',
      signal: controller.signal,
    })
    if (scope) responseScopes.set(response, scope)
    if (response.status === 403 && token && response.headers.get('X-AREX-Privacy') === 'pending') {
      onPrivacyPending?.(token)
    }
    if (!response.ok) throw await responseError(response)
    return response
  } catch (error) {
    releaseScope(scope)
    throw error
  }
}

export async function requestApi(path, options = {}) {
  const response = await fetchResponse(path, options)
  try {
    if (response.status === 204) return null
    const contentType = response.headers.get('content-type') ?? ''
    return contentType.includes('application/json') ? await response.json() : await response.blob()
  } finally {
    releaseResponse(response)
  }
}

export function uploadFile(path, file, fields = {}, token, signal) {
  const body = new FormData()
  body.append('file', file, file.name)
  for (const [name, value] of Object.entries(fields)) {
    if (value !== undefined && value !== null) body.append(name, String(value))
  }
  return requestApi(path, { method: 'POST', token, body, signal })
}

export async function downloadFile(path, { method = 'POST', body, token, companyId, filename = 'arex-export', signal, revokeDelay = 1000 } = {}) {
  const response = await fetchResponse(path, { method, body, token, companyId, signal })
  try {
    const blob = await response.blob()
    const disposition = response.headers.get('content-disposition') ?? ''
    const serverName = disposition.match(/filename\*=UTF-8''([^;]+)|filename="?([^";]+)"?/i)
    const safeName = decodeURIComponent(serverName?.[1] ?? serverName?.[2] ?? filename).replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_')
    const objectUrl = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = objectUrl
    link.download = safeName
    link.hidden = true
    document.body.append(link)
    link.click()
    link.remove()
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), revokeDelay)
  } finally {
    releaseResponse(response)
  }
}

export async function streamEvents(path, { body, token, signal, onEvent } = {}) {
  const response = await fetchResponse(path, {
    method: 'POST',
    body,
    token,
    signal,
    headers: { Accept: 'text/event-stream' },
  })
  if (!response.body) {
    releaseResponse(response)
    throw new Error('El navegador no pudo abrir el flujo SSE.')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let ended = false

  function consume(block) {
    const event = { type: 'message', data: [] }
    for (const line of block.split(/\r?\n/)) {
      if (line.startsWith('event:')) event.type = line.slice(6).trim() || 'message'
      if (line.startsWith('data:')) event.data.push(line.slice(5).trimStart())
    }
    if (!event.data.length) return
    const raw = event.data.join('\n')
    let data = raw
    try { data = JSON.parse(raw) } catch { /* SSE permite datos de texto sin JSON. */ }
    if (data && typeof data === 'object' && typeof data.error === 'string') throw new Error(data.error)
    if (data && typeof data === 'object' && data.done === true) ended = true
    onEvent?.({ type: event.type, data })
  }

  try {
    while (true) {
      const { value, done } = await reader.read()
      buffer += decoder.decode(value, { stream: !done })
      const blocks = buffer.split(/\r?\n\r?\n/)
      buffer = blocks.pop() ?? ''
      for (const block of blocks) consume(block)
      if (done) break
    }
    if (buffer.trim()) consume(buffer)
  } finally {
    reader.releaseLock()
    releaseResponse(response)
  }
  if (!ended) throw new Error('El flujo SSE terminó antes de enviar el evento final.')
}

export async function getApiHealth(signal) {
  return requestApi('/api/v1/health', { method: 'GET', signal })
}
