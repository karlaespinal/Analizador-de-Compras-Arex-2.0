import { getActiveCompanyId, setCompanyOwner } from './active-company.js'

let owner = ''
let sourceKey
let analysisKey
let activeSource
let activeAnalysis

export function getDatasetOwner() {
  return owner
}

export function setDatasetOwner(userId) {
  if (owner === userId) return
  owner = userId
  setCompanyOwner(userId)
  sourceKey = undefined
  selectScope()
}

function selectScope() {
  const scope = JSON.stringify([owner, getActiveCompanyId()])
  const nextKey = 'arex-active-dataset:' + scope
  if (nextKey === sourceKey) return
  sourceKey = nextKey
  analysisKey = 'arex-active-analysis:' + scope
  activeSource = readStoredSource()
  activeAnalysis = readStoredAnalysis()
}

function readStoredSource() {
  try {
    const stored = JSON.parse(window.sessionStorage.getItem(sourceKey) ?? 'null')
    return stored && typeof stored.dataset_id === 'string' ? stored : null
  } catch {
    return null
  }
}

function readStoredAnalysis() {
  try {
    const stored = JSON.parse(window.sessionStorage.getItem(analysisKey) ?? 'null')
    return stored && typeof stored.dataset_id === 'string' ? stored : null
  } catch {
    return null
  }
}

export function getActiveDataset() {
  selectScope()
  return activeSource ? { ...activeSource, mapping: { ...(activeSource.mapping ?? {}) } } : null
}

export function setActiveDataset(source) {
  selectScope()
  if (!source?.dataset_id || (source.company_id !== undefined && source.company_id !== getActiveCompanyId())) return null
  const previousReference = JSON.stringify([activeSource?.dataset_id, activeSource?.provenance?.space?.id,
    activeSource?.provenance?.space?.version])
  activeAnalysis = null
  activeSource = {
    dataset_id: source.dataset_id, version: source.version ?? undefined,
    filename: source.filename ?? 'Fuente de datos',
    source_kind: source.source_kind ?? 'data-lineal',
    company_id: Object.hasOwn(source, 'company_id') ? source.company_id : getActiveCompanyId(),
    selected_sheet: Object.hasOwn(source, 'selected_sheet') ? source.selected_sheet : activeSource?.selected_sheet ?? null,
    header_row: Number(source.header_row ?? activeSource?.header_row) || 1,
    notice: source.notice ?? '',
    provenance: source.provenance ? { ...source.provenance } :
      source.dataset_id === activeSource?.dataset_id ? activeSource.provenance ?? null : null,
    rows: Number(source.rows) || 0,
    columns: Array.isArray(source.columns) ? [...source.columns] : [],
    mapping: { ...(source.mapping ?? {}) },
    preview: Array.isArray(source.preview) ? source.preview : undefined,
  }
  try {
    window.sessionStorage.removeItem(analysisKey)
    const { preview, ...metadata } = activeSource
    if (metadata.provenance?.google_data || metadata.provenance?.drive) {
      const { transformations, ...origin } = metadata.provenance
      metadata.provenance = origin
    }
    window.sessionStorage.setItem(sourceKey, JSON.stringify(metadata))
  } catch {
    // El origen sigue disponible durante la navegación aunque el navegador bloquee el almacenamiento de sesión.
  }
  const nextReference = JSON.stringify([activeSource.dataset_id, activeSource.provenance?.space?.id,
    activeSource.provenance?.space?.version])
  if (previousReference !== nextReference) {
    window.dispatchEvent(new CustomEvent('arex:active-source-selected', {
      detail: { source: { dataset_id: activeSource.dataset_id, provenance: activeSource.provenance } },
    }))
  }
  return getActiveDataset()
}

export function getActiveAnalysis() {
  selectScope()
  return activeAnalysis ? { ...activeAnalysis, mapping: { ...(activeAnalysis.mapping ?? {}) } } : null
}

export function getDashboardDataset() {
  const companyId = getActiveCompanyId()
  const source = getActiveDataset()
  const analysis = getActiveAnalysis()
  const companySource = source?.company_id === companyId ? source : null
  const companyAnalysis = analysis?.company_id === companyId ? analysis : null
  return companyAnalysis ?? companySource
}

export function setActiveAnalysis(source) {
  selectScope()
  if (!source?.dataset_id || (source.company_id !== undefined && source.company_id !== getActiveCompanyId())) return null
  activeAnalysis = {
    dataset_id: source.dataset_id, version: source.version ?? undefined,
    filename: source.filename ?? 'Resultado Proyectado',
    source_kind: 'projected',
    company_id: source.company_id ?? getActiveCompanyId(),
    rows: Number(source.rows) || 0,
    columns: Array.isArray(source.columns) ? [...source.columns] : [],
    mapping: { ...(source.mapping ?? {}) },
  }
  try {
    window.sessionStorage.setItem(analysisKey, JSON.stringify(activeAnalysis))
  } catch {
    // El resultado sigue disponible en memoria durante la navegación actual.
  }
  return getActiveAnalysis()
}

export function clearActiveAnalysis(datasetId) {
  selectScope()
  if (datasetId && activeAnalysis?.dataset_id !== datasetId) return
  activeAnalysis = null
  try { window.sessionStorage.removeItem(analysisKey) } catch { /* El almacenamiento puede estar restringido. */ }
}

export function clearActiveDataset(datasetId) {
  selectScope()
  if (datasetId && activeSource?.dataset_id !== datasetId) return
  activeSource = null
  activeAnalysis = null
  try { window.sessionStorage.removeItem(sourceKey) } catch { /* La sesión del navegador puede estar restringida. */ }
  try { window.sessionStorage.removeItem(analysisKey) } catch { /* La sesión del navegador puede estar restringida. */ }
}
