import { requestApi } from './api-client.js'

export const DEFAULT_APPEARANCE = Object.freeze({
  font_family: 'Inter', base_size_px: 14, advanced_analysis_visible: false,
})
export const APPEARANCE_FONT_SIZES = Object.freeze([12, 13, 14, 15, 16, 18, 20])
export const APPEARANCE_FONTS = Object.freeze([
  'Inter', 'Roboto', 'Open Sans', 'Lato', 'Nunito Sans', 'Source Sans 3', 'Arial', 'System Default',
])

const CACHE_PREFIX = 'arex-appearance:'
const FONT_STACKS = {
  Inter: 'Inter, "Segoe UI Variable", "Segoe UI", sans-serif',
  Roboto: 'Roboto, "Segoe UI", Arial, sans-serif',
  'Open Sans': '"Open Sans", Arial, sans-serif',
  Lato: 'Lato, Arial, sans-serif',
  'Nunito Sans': '"Nunito Sans", Arial, sans-serif',
  'Source Sans 3': '"Source Sans 3", Arial, sans-serif',
  Arial: 'Arial, Helvetica, sans-serif',
  'System Default': 'system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
}

let activeUserId = ''
let preferences = { ...DEFAULT_APPEARANCE }

function normalizeAppearance(value = {}) {
  const fontFamily = APPEARANCE_FONTS.includes(value.font_family)
    ? value.font_family
    : DEFAULT_APPEARANCE.font_family
  const baseSize = APPEARANCE_FONT_SIZES.includes(Number(value.base_size_px))
    ? Number(value.base_size_px)
    : DEFAULT_APPEARANCE.base_size_px
  return {
    font_family: fontFamily,
    base_size_px: baseSize,
    advanced_analysis_visible: value.advanced_analysis_visible === true,
  }
}

function cacheKey(userId) {
  return `${CACHE_PREFIX}${userId}`
}

function readCache(userId) {
  if (!userId) return { ...DEFAULT_APPEARANCE }
  try {
    return normalizeAppearance(JSON.parse(window.localStorage.getItem(cacheKey(userId)) ?? '{}'))
  } catch {
    return { ...DEFAULT_APPEARANCE }
  }
}

function writeCache(userId, value) {
  if (!userId) return
  try { window.localStorage.setItem(cacheKey(userId), JSON.stringify(value)) } catch { /* Supabase sigue siendo la persistencia principal. */ }
}

function addFontPreconnects() {
  for (const [href, crossOrigin] of [
    ['https://fonts.googleapis.com', false],
    ['https://fonts.gstatic.com', true],
  ]) {
    if (document.head.querySelector(`link[rel="preconnect"][href="${href}"]`)) continue
    const link = document.createElement('link')
    link.rel = 'preconnect'
    link.href = href
    if (crossOrigin) link.crossOrigin = 'anonymous'
    document.head.append(link)
  }
}

function fontStylesheet(families, id) {
  if (document.getElementById(id)) return
  addFontPreconnects()
  const query = new URLSearchParams()
  for (const family of families) query.append('family', `${family}:wght@400;500;600;700`)
  query.set('display', 'swap')
  const link = document.createElement('link')
  link.id = id
  link.rel = 'stylesheet'
  link.href = `https://fonts.googleapis.com/css2?${query.toString()}`
  link.onerror = () => link.remove()
  document.head.append(link)
}

function loadSelectedFont(fontFamily) {
  if (['Arial', 'System Default'].includes(fontFamily)) return
  if (document.getElementById('arex-font-previews')) return
  fontStylesheet([fontFamily], `arex-font-${fontFamily.toLowerCase().replaceAll(' ', '-')}`)
}

export function fontStack(fontFamily) {
  return FONT_STACKS[fontFamily] ?? FONT_STACKS.Inter
}

export function applyAppearance(value = preferences) {
  preferences = normalizeAppearance(value)
  const root = document.documentElement
  const scale = preferences.base_size_px / 14
  root.style.setProperty('--arex-font-family', fontStack(preferences.font_family))
  root.style.setProperty('--arex-font-base', `${preferences.base_size_px}px`)
  root.style.setProperty('--arex-font-fluid-135', `${(1.35 * scale).toFixed(5)}vw`)
  root.style.setProperty('--arex-font-fluid-3', `${(3 * scale).toFixed(5)}vw`)
  root.style.setProperty('--arex-font-fluid-7', `${(7 * scale).toFixed(5)}vw`)
  root.style.setProperty('--arex-font-fluid-35', `${(3.5 * scale).toFixed(5)}vw`)
  root.style.setProperty('--arex-font-fluid-4', `${(4 * scale).toFixed(5)}vw`)
  loadSelectedFont(preferences.font_family)
  return { ...preferences }
}

export function primeAppearanceForUser(userId) {
  activeUserId = userId ?? ''
  preferences = readCache(activeUserId)
  return applyAppearance(preferences)
}

export async function loadAppearanceForUser(userId, accessToken) {
  const requestedUserId = userId ?? ''
  // A local edit or a new session replaces this object while the request runs.
  const initial = preferences
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), 4000)
  try {
    const stored = await requestApi('/api/v1/preferences/appearance', { token: accessToken, signal: controller.signal, companyId: null })
    if (activeUserId !== requestedUserId || preferences !== initial) return getAppearanceDraft()
    preferences = normalizeAppearance(stored)
    writeCache(requestedUserId, preferences)
  } catch {
    if (activeUserId !== requestedUserId || preferences !== initial) return getAppearanceDraft()
    preferences = readCache(requestedUserId)
  } finally {
    window.clearTimeout(timeout)
  }
  return applyAppearance(preferences)
}

export function getAppearanceDraft() {
  return { ...preferences }
}

export function setAppearanceDraft(changes) {
  return applyAppearance({ ...preferences, ...changes })
}

export async function saveAppearancePreferences(accessToken, value = preferences) {
  const requestedUserId = activeUserId
  const normalized = normalizeAppearance(value)
  const saved = await requestApi('/api/v1/preferences/appearance', {
    method: 'PUT',
    token: accessToken,
    body: normalized,
  })
  const canonical = normalizeAppearance(saved)
  writeCache(requestedUserId, canonical)
  if (activeUserId !== requestedUserId) return canonical
  preferences = canonical
  return applyAppearance(preferences)
}

export function resetAppearanceForSignedOutUser() {
  activeUserId = ''
  preferences = { ...DEFAULT_APPEARANCE }
  applyAppearance(preferences)
}

export function preloadAppearanceFontPreviews() {
  fontStylesheet(APPEARANCE_FONTS.filter((font) => !['Arial', 'System Default'].includes(font)), 'arex-font-previews')
}
