const STORAGE_KEY = 'arex-active-company'

export function getActiveCompanyId() {
  try {
    const companyId = window.sessionStorage.getItem(STORAGE_KEY)
    return companyId?.trim() || null
  } catch {
    return null
  }
}

export function setActiveCompanyId(companyId) {
  try {
    if (companyId) window.sessionStorage.setItem(STORAGE_KEY, companyId)
    else window.sessionStorage.removeItem(STORAGE_KEY)
  } catch {
    // El contexto de empresa permanece activo en la vista aunque el almacenamiento esté restringido.
  }
  return companyId || null
}