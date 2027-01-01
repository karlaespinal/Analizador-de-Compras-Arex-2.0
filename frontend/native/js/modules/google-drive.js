import { button, dataTable, element as el, feedback, field, selectInput, textInput } from '../core/dom.js'
import { requestApi } from '../services/api-client.js'
import { getActiveCompanyId } from '../services/active-company.js'
import { legalLinks } from '../components/legal-links.js'
import { setActiveDataset } from '../services/active-dataset.js'

const row = () => el('div', 'space-row')
const note = text => el('small', 'space-note', text)
const action = (label, fn, primary = false) => button(label,
  primary ? 'data-native-button' : 'data-native-button data-native-button--subtle', fn)
const api = (token, path = '', method = 'GET', body) => requestApi('/api/v1/drive' + path, {
  token, method, body, headers: { 'X-Requested-With': 'XMLHttpRequest' },
})
const auth = (token, path, method = 'GET') => requestApi('/api/v1/integrations/google/' + path, {
  token, method, oauthCookie: true, headers: {
    'X-Requested-With': 'XMLHttpRequest',
    ...(path === 'connect' ? { 'X-AREX-Google-Consent': 'drive-read-v1' } : {}),
  },
})
const labels = { available: 'Disponible', disabled: 'Deshabilitado', connected: 'Conectado',
  expired: 'Autorización expirada', disconnected: 'Desconectado' }
const timestamp = value => value && new Date(value).toLocaleString('es')

function showConsent(card, valid, proceed) {
  const dialog = el('dialog', 'drive-consent')
  dialog.setAttribute('aria-labelledby', 'drive-consent-title')
  const title = el('h2', 'drive-heading', 'Conectar Google Drive')
  title.id = 'drive-consent-title'
  const actions = row()
  actions.append(action('Cancelar', () => dialog.close()), action('Continuar con Google', () => {
    dialog.close()
    if (valid()) void proceed()
  }, true))
  dialog.append(title,
    el('p', '', 'Elige los archivos de Drive o las hojas de cálculo que quieras analizar. El permiso de Google permite gestionar los archivos seleccionados. AREX solo los lee para preparar tablas, indicadores y proyecciones.'),
    el('p', '', 'Google gestiona la autorización y el selector. AREX procesa los datos temporalmente en Cloudflare y guarda la autorización cifrada en Supabase. Si vinculas una fuente, conserva su nombre, identificador, encabezados y reglas para actualizarla cuando lo pidas.'),
    el('p', '', 'El asistente de IA no recibe estas tablas ni sus resultados. Puedes quitar los vínculos o desconectar Google desde Integraciones.'),
    legalLinks('Privacidad de la integración'), actions)
  dialog.addEventListener('close', () => dialog.remove(), { once: true })
  card.append(dialog)
  dialog.showModal()
}

const pilot = () => globalThis.AREX_CONFIG?.googleOwnerPilot === true

export function googleIntegration(container, token) {
  if (globalThis.AREX_CONFIG?.googleConnector === false && !pilot()) return
  const card = el('section', 'data-native-card space-panel drive-settings')
  card.hidden = pilot()
  card.append(el('h2', '', 'Integraciones'), el('h3', 'drive-heading', 'Google Drive y Google Sheets'),
    note('Elige archivos de tu cuenta para analizarlos en AREX. El permiso de Google permite editar los archivos elegidos. AREX solo los lee.'))
  const status = el('div')
  status.setAttribute('role', 'status')
  const controls = row()
  card.append(status,
    note('Si conectas Google, AREX guardará la autorización cifrada para leer los archivos que elijas. Un vínculo conserva la referencia y las reglas de análisis. Puedes desconectar la cuenta aquí.'),
    legalLinks('Documentos de Integraciones'), controls)
  container.append(card)
  const company = getActiveCompanyId()
  const valid = () => card.isConnected && company === getActiveCompanyId()
  if (!company) { status.append(note('Selecciona una empresa activa.')); return }
  const show = message => status.replaceChildren(note(message))
  const failed = error => {
    if (!valid()) return
    status.replaceChildren(feedback('error', 'Error de conexión. ' + error.message))
    controls.replaceChildren(action('Consultar estado', load))
  }
  async function load() {
    controls.replaceChildren()
    show('Consultando conexión…')
    try {
      const info = await auth(token, 'status')
      if (!valid()) return
      card.hidden = pilot() && !info.enabled
      if (card.hidden) return
      show([labels[info.status], info.account_label, info.created_at && 'Conexión ' + timestamp(info.created_at),
        info.last_used_at && 'Último uso ' + timestamp(info.last_used_at)].filter(Boolean).join(' · '))
      if (!info.enabled) { status.append(note(' · En preparación. El administrador debe completar la configuración.')); return }
      if (info.origin !== location.origin) throw new Error('Usa el origen autorizado para la conexión.')
      const linked = ['connected', 'expired'].includes(info.status)
      controls.append(action(linked ? 'Reconectar' : 'Conectar cuenta', () => showConsent(card, valid, connect), true))
      if (linked) controls.append(action('Desconectar', async () => {
        if (!confirm('¿Revocar el permiso y quitar los vínculos de esta cuenta? Los archivos originales permanecerán en Google.')) return
        controls.replaceChildren()
        show('Desconectando…')
        try {
          await auth(token, 'disconnect', 'POST')
          await load()
        } catch (error) { failed(error) }
      }))
    } catch (error) { failed(error) }
  }
  async function connect() {
    const popup = window.open('about:blank', '_blank', 'popup,width=540,height=720')
    if (!popup) { failed(new Error('Permite las ventanas emergentes de AREX.')); return }
    popup.opener = null
    controls.replaceChildren()
    show('Conectando…')
    const channel = new BroadcastChannel('arex-google-return')
    let done = false
    const clean = () => {
      done = true
      channel.close()
      window.clearInterval(timer)
      if (!popup.closed) popup.close()
    }
    let closedAt = 0
    const end = Date.now() + 300000
    const timer = window.setInterval(() => {
      if (popup.closed && !closedAt) closedAt = Date.now()
      if (!valid() || Date.now() > end || (closedAt && Date.now() - closedAt > 1800)) {
        clean()
        failed(new Error('Se canceló la autorización o se agotó el tiempo.'))
      }
    }, 500)
    channel.onmessage = async event => {
      if (done || !valid() || event.data !== 'finish') return
      clean()
      try {
        await auth(token, 'finish', 'POST')
        if (valid()) await load()
      } catch (error) { failed(error) }
    }
    try {
      const start = await auth(token, 'connect', 'POST')
      if (done || !valid()) { clean(); return }
      const url = new URL(start.authorization_url)
      if (url.origin !== 'https://accounts.google.com') throw new Error('El destino no es válido.')
      popup.location.replace(url.href)
    } catch (error) { clean(); failed(error) }
  }
  void load()
}

export async function commitDrive(token, data) {
  if (data.company_id !== getActiveCompanyId()) throw new Error('La empresa activa cambió.')
  return api(token, '/sources/' + data.provenance.drive.id + '/commit', 'POST', { dataset_id: data.dataset_id })
}

export function releaseCandidate(token, data) {
  if (data?.company_id && data.company_id === getActiveCompanyId()) {
    void requestApi('/api/v1/data/' + encodeURIComponent(data.dataset_id), { token, method: 'DELETE' }).catch(() => {})
  }
}

const scripts = new Map()
function script(url) {
  if (!scripts.has(url)) scripts.set(url, new Promise((resolve, reject) => {
    const node = document.createElement('script')
    node.async = true
    node.src = url
    node.referrerPolicy = 'strict-origin'
    node.onload = resolve
    node.onerror = () => {
      scripts.delete(url)
      node.remove()
      reject(new Error('No se pudo cargar Google. Comprueba la conexión y vuelve a intentarlo.'))
    }
    document.head.append(node)
  }))
  return scripts.get(url)
}

async function pick(config, token, valid) {
  await script('https://apis.google.com/js/api.js')
  await new Promise((resolve, reject) => {
    const fail = () => reject(new Error('No se pudo abrir el selector de Google Drive.'))
    window.gapi.load('picker', { callback: resolve, onerror: fail, timeout: 12000, ontimeout: fail })
  })
  if (!valid()) return
  const grant = await auth(token, 'picker-token', 'POST')
  if (!valid()) return
  const picker = window.google.picker
  const types = ['application/vnd.google-apps.spreadsheet', 'text/csv', 'application/csv',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'application/vnd.ms-excel.sheet.macroEnabled.12'].join(',')
  return new Promise((resolve, reject) => {
    const view = new picker.DocsView(picker.ViewId.DOCS).setIncludeFolders(true).setSelectFolderEnabled(false).setMimeTypes(types)
    const dialog = new picker.PickerBuilder().setAppId(config.project).setDeveloperKey(config.picker_key)
      .setOAuthToken(grant.access_token).setOrigin(location.origin).setLocale('es').addView(view)
      .setCallback(event => {
        if (event.action === picker.Action.PICKED) resolve(event.docs[0]?.id)
        else if (event.action === picker.Action.CANCEL) resolve(null)
        else if (event.action === 'error') reject(new Error('Google no permitió abrir el archivo.'))
      }).build()
    dialog.setVisible(true)
  })
}

export async function refreshDrive(token, source) {
  const company = getActiveCompanyId()
  const drive = source?.provenance?.drive
  if (!drive?.id || source.company_id !== company) throw new Error('Vuelve a abrir el vínculo de Drive.')
  const data = await api(token, '/sources/' + drive.id + '/open', 'POST', { current: source.dataset_id, staged: true })
  if (company !== getActiveCompanyId()) throw new Error('La empresa activa cambió.')
  if (data.unchanged) {
    drive.refresh_minutes = data.refresh_minutes
    return null
  }
  return { ...data, company_id: company, mapping: { ...data.mapping, ...source.mapping } }
}

export function driveInfo(source) {
  const d = source?.provenance?.drive
  if (!d) return ''
  return [d.native ? 'Google Sheets' : 'Google Drive', source.filename, d.sheet, d.selection, 'Versión ' + d.version,
    d.id ? 'Vinculado' : 'Copia temporal'].filter(Boolean).join(' · ')
}

export function drivePanel(container, token, destination, opened, active = null, options = {}) {
  if (globalThis.AREX_CONFIG?.googleConnector === false && !pilot()) return
  const company = getActiveCompanyId()
  if (!company || !token) return
  const panel = el('details', 'company-panel space-panel drive-panel' + (options.library ? ' drive-panel--library' : ''))
  const title = el('summary', '', 'Google Drive')
  title.append(note('Google Sheets, Excel y CSV · Importar o abrir un vínculo'))
  const status = el('div')
  status.setAttribute('role', 'status')
  const body = el('div', 'space-panel')
  const connection = el('div')
  const content = el('div', 'space-panel')
  panel.append(title, status, body)
  body.append(connection, action('Elegir archivos de Drive', () => run(async () => {
    const info = await auth(token, 'status')
    if (!valid()) return
    if (info.status !== 'connected') {
      connection.replaceChildren(note((labels[info.status] || 'Sin conexión') + ' · Gestiona Google Drive desde Configuración → Integraciones.'))
      content.replaceChildren()
      return
    }
    if (info.origin !== location.origin) throw new Error('Abre AREX en el dominio autorizado para Google Drive.')
    const config = await api(token)
    if (!valid()) return
    const id = await pick(config, token, valid)
    if (id && valid()) choose(id, await api(token, '/inspect', 'POST', { file_id: id }))
  }), true), content)
  panel.hidden = pilot()
  container.append(panel)
  let loading = false
  const valid = () => panel.isConnected && company === getActiveCompanyId()
  const run = async task => {
    if (!valid() || loading) return
    loading = body.inert = true
    status.replaceChildren(note('Consultando Google Drive…'))
    try {
      await task()
      if (valid()) status.replaceChildren()
    } catch (err) {
      if (valid()) status.replaceChildren(feedback('error', err.message), action('Volver a consultar', () => run(load)))
    } finally {
      loading = body.inert = false
    }
  }

  function open(data, dashboard) {
    if (!valid()) return
    const source = { ...data, company_id: company }
    if (!['En vivo', 'Dashboard'].includes(destination)) setActiveDataset(source)
    opened(source, dashboard)
  }

  function updateActive(id, minutes) {
    const drive = active?.provenance?.drive
    if (!valid() || !drive?.id || (id && drive.id !== id)) return
    if (minutes === null) drive.id = null
    drive.refresh_minutes = minutes ?? 0
    options.changed?.()
  }

  function choose(fileId, meta) {
    const form = el('div', 'space-filters')
    const sheet = selectInput('drive-sheet', meta.sheets, meta.sheets[0])
    if (meta.sheets.length) form.append(field('Hoja', sheet))
    const range = textInput({ name: 'drive-range', placeholder: 'Toda la hoja o A1:AF20001', maxLength: 24 })
    if (meta.native) form.append(field('Rango opcional', range))
    const first = textInput({ name: 'drive-first', type: 'number', min: 1, max: 250000, value: 1, required: true })
    const last = textInput({ name: 'drive-last', type: 'number', min: 1, max: 250000, placeholder: 'Hasta el final' })
    const header = textInput({ name: 'drive-header', type: 'number', min: 1, max: 50, value: 1, required: true })
    form.append(field('Fila de encabezado', header))
    if (!meta.native) form.append(field('Primera fila de datos', first), field('Última fila de datos', last))
    const sample = el('div', 'space-panel')
    form.oninput = () => sample.replaceChildren()
    const preview = action('Vista previa', () => run(async () => {
      if (!header.reportValidity() || !first.reportValidity() || !last.reportValidity()) return
      sample.replaceChildren()
      const selection = { file_id: fileId, sheet: sheet.value, selection: range.value.trim().toUpperCase(),
        first_row: Number(first.value), last_row: last.value ? Number(last.value) : null,
        header_row: Number(header.value), expected_version: meta.version }
      const data = await api(token, '/preview', 'POST', selection)
      if (!valid()) return
      const controls = row()
      const importFile = link => run(async () => {
        const result = await api(token, '/open', 'POST', { ...selection, link })
        open(result)
      })
      controls.append(action('Importar una vez', () => importFile(false)),
        action('Vincular y abrir', () => importFile(true), true))
      sample.append(el('strong', '', data.rows.toLocaleString('es') + ' filas · ' + data.columns.length + ' columnas'),
        dataTable(data.columns, data.preview.slice(0, 20)),
        note('Vincular conserva la referencia, los encabezados y la configuración, incluidas las reglas y valores de edición. Las filas se leen de Google al abrir o actualizar. Puedes desvincular la fuente cuando quieras.'), controls)
    }), true)
    form.append(preview, action('Cancelar', () => run(load)))
    content.replaceChildren(el('strong', '', meta.name), form,
      note(meta.native ? 'La primera fila del rango es la fila 1. Se leen valores calculados y fechas formateadas. Los importes y porcentajes se reciben como números.' :
        'Las filas de datos se cuentan desde 1 después del encabezado. La última fila se incluye. No se ejecutan macros.'), sample)
  }

  async function load() {
    const info = await auth(token, 'status')
    if (!valid()) return
    connection.replaceChildren()
    content.replaceChildren()
    if (info.status !== 'connected') {
      connection.append(note((labels[info.status] || 'Sin conexión') + ' · Gestiona Google Drive desde Configuración → Integraciones.'))
      return
    }
    if (info.origin !== location.origin) throw new Error('Abre AREX en el dominio autorizado para Google Drive.')
    const config = await api(token)
    if (!valid()) return
    connection.append(note('Conectado · ' + (info.account_label || 'Google Drive') + ' · Actualización manual'))
    if (!config.sources.length) content.append(note('Todavía no hay archivos vinculados a esta cuenta de AREX.'))
    for (const source of config.sources) {
      const item = el('article', 'space-source')
      const path = '/sources/' + source.id
      const actions = row()
      const save = (mapping, dashboard) => run(async () => {
        await api(token, path, 'PATCH', { mapping, dashboard })
        if (valid()) {
          await load()
          body.prepend(feedback('info', 'Configuración guardada.'))
        }
      })
      actions.append(action('Abrir en ' + destination, () => run(async () => open(await api(token, path + '/open', 'POST', {}), source.dashboard)), true),
        action('Historial', () => run(async () => {
          const result = await api(token, path + '/history')
          details.replaceChildren(...result.events.map(e => note([timestamp(e.checked_at),
            ({ opened: 'Apertura', changed: 'Actualización', failed: 'Error' })[e.status], e.version && 'V. ' + e.version].filter(Boolean).join(' · '))))
        })))
      const details = el('div', 'space-panel')
      if (options.library) actions.append(action('Actualizar datos', () => run(async () => {
        const data = await api(token, path + '/open', 'POST', { check_version: source.version })
        if (data.unchanged) {
          await load()
          body.prepend(feedback('info', 'El vínculo ya contiene la última versión de Google.'))
        } else open(data)
      })))
      if (options.view && active?.provenance?.drive?.id === source.id) {
        actions.append(action('Guardar vista del Dashboard', () => save(undefined, options.view())))
      }
      if (destination === 'Datos Lineal' && active?.provenance?.drive?.id === source.id) {
        actions.append(action('Guardar asignación de columnas', () => save(active.mapping)))
      }
      actions.append(action('Desvincular', () => {
        if (confirm('¿Quitar el vínculo? El original y las copias guardadas se conservarán.')) {
          void run(async () => { await api(token, path, 'DELETE'); updateActive(source.id, null); if (valid()) await load() })
        }
      }))
      item.append(el('strong', '', (source.native ? 'Google Sheets' : 'Google Drive') + ' · ' + source.name), note([source.sheet, source.selection, 'Encabezado ' + source.header_row,
        !source.native && 'Filas ' + (source.first_row || 1) + ' – ' + (source.last_row || 'final'),
        'Versión ' + source.version, 'Última consulta correcta ' + new Date(source.checked_at).toLocaleString('es')].filter(Boolean).join(' · ')))
      if (source.last_status === 'failed') item.append(feedback('info', 'La última lectura falló. Comprueba las columnas y el acceso.'))
      item.append(actions, details)
      content.append(item)
    }
  }
  panel.ontoggle = () => { if (panel.open) void run(load) }
  if (pilot()) {
    void auth(token, 'status').then(info => {
      if (!valid() || !info.enabled) return
      panel.hidden = false
      if (options.library) panel.open = true
    }).catch(() => { panel.hidden = true })
  } else if (options.library) panel.open = true
}
