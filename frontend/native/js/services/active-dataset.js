import { getActiveCompanyId } from './active-company.js'

const STORAGE_KEY = 'arex-active-dataset'
const ANALYSIS_STORAGE_KEY = 'arex-active-analysis'

function readStoredSource() {
  try {
    const stored = JSON.parse(window.sessionStorage.getItem(STORAGE_KEY) ?? 'null')
    return stored && typeof stored.dataset_id === 'string' ? stored : null
  } catch {
    return null
  }
}

function readStoredAnalysis() {
  try {
    const stored = JSON.parse(window.sessionStorage.getItem(ANALYSIS_STORAGE_KEY) ?? 'null')
    return stored && typeof stored.dataset_id === 'string' ? stored : null
  } catch {
    return null
  }
}

let activeSource = readStoredSource()
let activeAnalysis = readStoredAnalysis()

export function getActiveDataset() {
  return activeSource ? { ...activeSource, mapping: { ...(activeSource.mapping ?? {}) } } : null
}

export function setActiveDataset(source) {
  if (!source?.dataset_id) return null
  activeAnalysis = null
  activeSource = {
    dataset_id: source.dataset_id, version: source.version ?? undefined,
    filename: source.filename ?? 'Fuente de datos',
    source_kind: source.source_kind ?? 'data-lineal',
    company_id: Object.hasOwn(source, 'company_id') ? source.company_id : activeSource?.company_id ?? null,
    selected_sheet: Object.hasOwn(source, 'selected_sheet') ? source.selected_sheet : activeSource?.selected_sheet ?? null,
    header_row: Number(source.header_row ?? activeSource?.header_row) || 1,
    notice: source.notice ?? '',
    rows: Number(source.rows) || 0,
    columns: Array.isArray(source.columns) ? [...source.columns] : [],
    mapping: { ...(source.mapping ?? {}) },
    preview: Array.isArray(source.preview) ? source.preview : undefined,
  }
  try {
    window.sessionStorage.removeItem(ANALYSIS_STORAGE_KEY)
    const { preview, ...metadata } = activeSource
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(metadata))
  } catch {
    // El origen sigue disponible durante la navegación aunque el navegador bloquee el almacenamiento de sesión.
  }
  return getActiveDataset()
}

export function getActiveAnalysis() {
  return activeAnalysis ? { ...activeAnalysis, mapping: { ...(activeAnalysis.mapping ?? {}) } } : null
}

export function getDashboardDataset() {
  const companyId = getActiveCompanyId()
  const source = getActiveDataset()
  const analysis = getActiveAnalysis()
  const companySource = source?.company_id === companyId || !source?.company_id ? source : null
  const companyAnalysis = analysis?.company_id === companyId ? analysis : null
  return companyAnalysis ?? companySource
}

export function setActiveAnalysis(source) {
  if (!source?.dataset_id) return null
  activeAnalysis = {
    dataset_id: source.dataset_id, version: source.version ?? undefined,
    filename: source.filename ?? 'Resultado Proyectado',
    source_kind: 'projected',
    company_id: source.company_id ?? null,
    rows: Number(source.rows) || 0,
    columns: Array.isArray(source.columns) ? [...source.columns] : [],
    mapping: { ...(source.mapping ?? {}) },
  }
  try {
    window.sessionStorage.setItem(ANALYSIS_STORAGE_KEY, JSON.stringify(activeAnalysis))
  } catch {
    // El resultado sigue disponible en memoria durante la navegación actual.
  }
  return getActiveAnalysis()
}

export function clearActiveAnalysis(datasetId) {
  if (datasetId && activeAnalysis?.dataset_id !== datasetId) return
  activeAnalysis = null
  try { window.sessionStorage.removeItem(ANALYSIS_STORAGE_KEY) } catch { /* El almacenamiento puede estar restringido. */ }
}

export function clearActiveDataset(datasetId) {
  if (datasetId && activeSource?.dataset_id !== datasetId) return
  activeSource = null
  activeAnalysis = null
  try { window.sessionStorage.removeItem(STORAGE_KEY) } catch { /* La sesión del navegador puede estar restringida. */ }
  try { window.sessionStorage.removeItem(ANALYSIS_STORAGE_KEY) } catch { /* La sesión del navegador puede estar restringida. */ }
}