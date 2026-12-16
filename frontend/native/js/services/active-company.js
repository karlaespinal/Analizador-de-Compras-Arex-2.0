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
  try {
    if (companyId) window.sessionStorage.setItem(storageKey, companyId)
    else window.sessionStorage.removeItem(storageKey)
  } catch {
    // El contexto de empresa permanece activo en la vista aunque el almacenamiento esté restringido.
  }
  return companyId || null
}