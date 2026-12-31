import { getActiveDataset, clearActiveDataset, setActiveDataset } from './active-dataset.js'
import { requestApi } from './api-client.js'

const base = '/api/v1/space'

export async function persistActiveWorkspaceSource(token, module, source) {
  const saved = source?.provenance?.space
  if (saved?.id && Number.isInteger(Number(saved.version)) && Number(saved.version) > 0) {
    return requestApi(`${base}/active/${encodeURIComponent(saved.id)}/${Number(saved.version)}?module=${module}`,
      { token, method: 'PUT' })
  }
  return requestApi(`${base}/active?module=${module}`, { token, method: 'DELETE' })
}

function adopt(source, current) {
  if (current?.dataset_id === source?.dataset_id) return current
  return setActiveDataset(source)
}

export async function restoreActiveWorkspaceSource(token, module = 'shared', isCurrent = () => true) {
  const current = getActiveDataset()
  const isRestorationCurrent = () => isCurrent() && getActiveDataset()?.dataset_id === current?.dataset_id
  const query = new URLSearchParams({ module })
  if (current?.dataset_id) query.set('dataset_id', current.dataset_id)
  const active = await requestApi(`${base}/active?${query}`, { token })
  if (!isRestorationCurrent()) return null
  if (active?.active !== false) return adopt(active, current)

  const saved = current?.provenance?.space
  if (saved?.id && Number(saved.version) > 0) {
    const opened = await requestApi(`${base}/${encodeURIComponent(saved.id)}/${Number(saved.version)}/open?module=${module}`,
      { token, method: 'POST' })
    if (!isRestorationCurrent()) return null
    return adopt(opened, current)
  }

  if (!current?.dataset_id) return null
  try {
    await requestApi(`/api/v1/data/metadata/${encodeURIComponent(current.dataset_id)}`, { token })
    return isRestorationCurrent() ? current : null
  } catch (error) {
    if (error.status !== 404) throw error
    if (!isRestorationCurrent()) return null
    clearActiveDataset(current.dataset_id)
    return null
  }
}