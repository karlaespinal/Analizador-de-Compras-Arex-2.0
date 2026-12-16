function normalizeRoute(route) {
  return String(route ?? '').replace(/^\/+|\/+$/g, '')
}

export function currentRoute() {
  if (!window.location.hash.startsWith('#/')) return ''
  return normalizeRoute(window.location.hash.slice(2).split('?')[0])
}

export function navigate(route, { replace = false } = {}) {
  const destination = `#/${normalizeRoute(route)}`
  if (window.location.hash === destination) {
    window.dispatchEvent(new Event('arex:navigate'))
    return
  }
  if (replace) {
    window.history.replaceState(null, document.title, `${window.location.pathname}${window.location.search}${destination}`)
    window.dispatchEvent(new Event('arex:navigate'))
    return
  }
  window.location.hash = destination
}

export function observeNavigation(callback) {
  window.addEventListener('hashchange', callback)
  window.addEventListener('arex:navigate', callback)
  return () => {
    window.removeEventListener('hashchange', callback)
    window.removeEventListener('arex:navigate', callback)
  }
}