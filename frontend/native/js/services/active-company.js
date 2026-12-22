let storageKey = 'arex-active-company'

export function setCompanyOwner(userId) {
  storageKey = userId ? 'arex-active-company:' + userId : 'arex-active-company'
}

export function getActiveCompanyId() {
  try {
    const companyId = window.sessionStorage.getItem(storageKey)
    return companyId?.trim() || null
  } catch {
    return null
  }
}

export function setActiveCompanyId(companyId) {
  const previous = getActiveCompanyId()
  const next = companyId?.trim() || null
  try {
    if (next) window.sessionStorage.setItem(storageKey, next)
    else window.sessionStorage.removeItem(storageKey)
  } catch {
    // El contexto de empresa permanece activo en la vista aunque el almacenamiento esté restringido.
  }
  if (previous !== next && typeof window !== 'undefined') {
    const change = new CustomEvent('arex:active-company-changed', { detail: { companyId: next } })
    window.dispatchEvent(change)
  }
  return next
}