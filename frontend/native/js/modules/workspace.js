import { button, element as el, feedback, field, selectInput, textInput } from '../core/dom.js'
import { navigate } from '../core/router.js'
import { downloadFile, requestApi } from '../services/api-client.js'
import { getActiveCompanyId } from '../services/active-company.js'
import { getActiveDataset, setActiveDataset } from '../services/active-dataset.js'
import { getCompanyContext } from '../services/company-context.js'
import { drivePanel } from './google-drive.js'

const base = '/api/v1/space'
const libraryCache = new Map()
const libraryCacheEpochs = new Map()
const libraryCacheTtl = 60_000
const categories = ['Ventas', 'Inventario', 'Compras', 'Clientes', 'Proveedores', 'Proyectado', 'Otros']
const gb = 1_000_000_000
const num = value => Number(value).toLocaleString('es-DO', { maximumFractionDigits: 2 })
const size = n => n >= gb ? num(n / gb) + ' GB' : n >= 1e6 ? num(n / 1e6) + ' MB' : n >= 1000 ? num(n / 1000) + ' KB' : n + ' B'
const date = value => new Date(value).toLocaleString('es-DO', { dateStyle: 'medium', timeStyle: 'short' })
const block = (cls = 'space-row') => el('div', cls)
const small = value => el('small', 'space-note', value)
const action = (label, click, primary = false, options) =>
  button(label, primary ? 'data-native-button' : 'data-native-button data-native-button--subtle', click, options)
const api = (token, path = '', method = 'GET', body) => requestApi(base + path, { token, method, body })
const writable = () => ['admin_empresa', 'analista'].includes(getCompanyContext().companies.find(c => c.id === getActiveCompanyId())?.role_code)
const libraryCacheKey = company => {
  const userId = getCompanyContext().userId
  return userId && company ? JSON.stringify([userId, company]) : null
}

function invalidateLibraryCache(company) {
  const key = libraryCacheKey(company)
  if (!key) return
  libraryCacheEpochs.set(key, (libraryCacheEpochs.get(key) || 0) + 1)
  const entry = libraryCache.get(key)
  if (entry) {
    entry.pending = null
    entry.fetchedAt = 0
  }
}

function fetchLibrary(token, key) {
  let entry = key ? libraryCache.get(key) : null
  if (entry?.pending) return entry.pending
  entry ??= {}
  const current = entry
  const epoch = key ? libraryCacheEpochs.get(key) || 0 : 0
  const pending = api(token).then(result => {
    if (key && libraryCache.get(key) === current && (libraryCacheEpochs.get(key) || 0) === epoch) {
      current.library = result
      current.fetchedAt = Date.now()
    }
    return result
  }).finally(() => {
    if (current.pending === pending) current.pending = null
  })
  current.pending = pending
  if (key) libraryCache.set(key, current)
  return pending
}

function progress(label) {
  const row = block()
  row.setAttribute('role', 'status')
  row.append(el('progress'), small(label))
  return row
}

function pane(title, subtitle) {
  const section = el('section', 'company-panel space-panel')
  section.append(el('h2', '', title), small(subtitle))
  return section
}

function capacity(root, { quota, used, reserved, warning, critical, global_full }, extras) {
  const percent = (used + reserved) * 100 / quota
  const metrics = block('space-metrics')
  const status = percent >= 100 || global_full ? 'Escrituras bloqueadas' : percent >= critical ? 'Crítico' : percent >= warning ? 'Preventivo' : 'Disponible'
  for (const [key, value] of [['Capacidad', size(quota)], ['Utilizado', size(used)],
    ['Disponible', size(Math.max(0, quota - used - reserved))], ...extras, ['Estado', status]]) {
    const item = block('company-summary-card')
    item.append(small(key), el('strong', 'company-summary-value', value))
    metrics.append(item)
  }
  const bar = el('progress', 'space-meter')
  bar.max = 100
  bar.value = Math.min(percent, 100)
  bar.setAttribute('aria-label', 'Ocupación y reservas')
  root.append(metrics, bar, small(num(percent) + ' % ocupado o reservado · ' + size(reserved) + ' en transferencia'))
  if (percent >= warning || global_full) root.append(feedback('info', status + '. El historial y la papelera también ocupan espacio.'))
}

function editor(root, token, { dataset, result, file, source, update = false, metadata = false, done }) {
  const company = getActiveCompanyId()
  const dialog = el('dialog', 'space-dialog')
  const form = el('form', 'space-panel')
  const title = metadata ? 'Editar información' : update ? 'Guardar una nueva versión' : 'Guardar en Mi Espacio'
  form.append(el('h2', '', title))
  const name = textInput({ name: 'name', value: source?.name || (result ? 'Proyectado' : dataset.filename), required: true, maxLength: 120 })
  const category = textInput({ name: 'category', value: source?.category || (result ? 'Proyectado' : 'Otros'), required: true, maxLength: 60 })
  const choices = el('datalist')
  choices.id = 'space-categories'
  for (const item of categories) choices.append(new Option(item, item))
  category.setAttribute('list', choices.id)
  const description = textInput({ name: 'description', value: source?.description ?? '', maxLength: 500 })
  if (!update) form.append(field('Nombre', name), choices, field('Categoría', category), field('Descripción', description))
  else form.append(small('Guardar la tabla activa «' + dataset.filename + '» en «' + source.name + '». Se conservarán las versiones anteriores.'))
  const table = selectInput('table', [{ value: 'current', label: 'Tabla actual con cambios' }, { value: 'original', label: 'Tabla al abrir la sesión' }], 'current')
  if (dataset) form.append(field('Datos que se guardarán', table))
  const include = textInput({ type: 'checkbox', name: 'original' })
  const google = !metadata && Boolean(dataset?.provenance?.google_data || dataset?.provenance?.drive || result?.google_data)
  const permission = textInput({ type: 'checkbox', name: 'google_copy_authorized' })
  if (google) {
    permission.required = true
    form.append(field('Soy titular del contenido o tengo autorización expresa del titular para guardar esta copia independiente en Mi Espacio. Permanecerá después de desconectar Google.', permission))
  } else if (file) form.append(field('Conservar también el archivo completo, incluidas otras hojas o macros', include))
  form.append(small(metadata ? 'Estos cambios no alteran las filas guardadas.' : 'Copia privada y persistente. Se descontará de la cuota de tu empresa.'))
  const controls = block()
  const save = action('Confirmar y guardar', null, true, { type: 'submit' })
  const cancel = action('Cancelar', () => dialog.close())
  const message = block()
  controls.append(cancel, save)
  form.append(message, controls)
  dialog.append(form)
  root.append(dialog)
  dialog.addEventListener('close', () => dialog.remove())
  dialog.addEventListener('cancel', event => { if (save.disabled) event.preventDefault() })
  dialog.showModal()
  let requestId = crypto.randomUUID()
  form.oninput = () => { requestId = crypto.randomUUID() }
  form.onsubmit = async event => {
    event.preventDefault()
    if (save.disabled || company !== getActiveCompanyId()) return
    save.disabled = cancel.disabled = true
    message.replaceChildren(progress('Guardando y verificando la copia…'))
    try {
      const fields = { name: name.value.trim(), category: category.value.trim(), description: description.value.trim() }
      if (metadata) {
        await api(token, '/' + source.id, 'PATCH', { ...fields, action: 'metadata' })
        invalidateLibraryCache(company)
      } else {
        const body = new FormData()
        body.append('command', JSON.stringify({ ...fields, request_id: requestId, confirm: true,
          ...(google ? { google_copy_authorized: permission.checked } : {}),
          dataset_id: dataset?.dataset_id, edit_version: dataset?.version, result_id: result?.result_id,
          source_id: update ? source.id : null, expected_version: update ? source.current_version : null,
          table: table.value, keep_original: include.checked }))
        if (include.checked) body.append('original', file)
        const saved = await api(token, '/save', 'POST', body)
        invalidateLibraryCache(company)
        if (!root.isConnected || company !== getActiveCompanyId()) return
        if (dataset && getActiveDataset()?.dataset_id === dataset.dataset_id) {
          dataset.provenance = { ...dataset.provenance, space: { id: saved.id, current: saved.number, version: saved.number } }
          setActiveDataset(dataset)
        }
      }
      dialog.close()
      if (root.isConnected) done()
    } catch (error) {
      message.replaceChildren(feedback('error', error.message))
      save.disabled = cancel.disabled = false
    }
  }
}

export function saveControls(root, token, dataset, result = null, file = null, primaryGroup = null) {
  if (!writable()) return
  if ((dataset?.provenance?.drive || dataset?.provenance?.google_data || result?.google_data) &&
      !['localhost', '127.0.0.1'].includes(location.hostname)) {
    root.append(small('Esta fuente procede de Google. Puedes trabajar con el vínculo sin guardar una copia permanente.'))
    return
  }
  const tools = block('space-panel')
  const primary = action(result ? 'Guardar resultado en Mi Espacio' : 'Guardar en Mi Espacio', null, true)
  // Keep the save dialog and notifications outside the import form.
  if (primaryGroup) primaryGroup.prepend(primary)
  const draw = message => {
    const actions = block('space-row space-save-actions')
    const ref = dataset?.provenance?.space
    const start = async update => {
      const company = getActiveCompanyId()
      tools.inert = true
      primary.disabled = true
      try {
        const status = await api(token, '/storage/status')
        if (!tools.isConnected || company !== getActiveCompanyId()) return
        if (!status.storage_configured) {
          if (primaryGroup) primary.remove()
          tools.replaceChildren(feedback('info', 'Mi Espacio está en modo de consulta. Conserva una copia local de tu trabajo.'))
          return
        }
        editor(tools, token, { dataset, result, file, update,
          source: update ? { id: ref.id, name: dataset.filename, current_version: ref.current } : null,
          done: () => draw('Guardado en Mi Espacio. Puedes cerrar la sesión temporal.') })
      } catch (error) {
        tools.replaceChildren(...(actions.childElementCount ? [actions] : []), feedback('error', error.message))
      } finally {
        primary.disabled = false
        tools.inert = false
      }
    }
    primary.onclick = () => start(false)
    if (!primaryGroup) actions.append(primary)
    if (ref) {
      actions.append(action('Guardar cambios', () => start(true)),
        action('Guardar como nueva versión', () => start(true)),
        action('Guardar como nueva fuente', () => start(false)))
    }
    tools.replaceChildren()
    if (actions.childElementCount) tools.append(actions)
    if (message) tools.append(feedback('success', message))
  }
  draw()
  root.append(tools)
}

function catalog(root, token, destination, opened) {
  const company = getActiveCompanyId()
  const userId = getCompanyContext().userId
  const cacheKey = libraryCacheKey(company)
  const status = block()
  const body = block('space-panel')
  const search = textInput({ type: 'search', placeholder: 'Buscar por nombre', name: 'space-name' })
  const category = el('select')
  const sort = selectInput('order', ['Recientes', 'Nombre', 'Tamaño'], 'Recientes')
  let trash = false
  let busy = false
  let library
  let loadId = 0
  const valid = () => root.isConnected && company === getActiveCompanyId() && userId === getCompanyContext().userId
  async function run(label, task, refresh = false) {
    if (busy || !valid()) return
    busy = true
    status.replaceChildren(progress(label))
    root.inert = true
    try {
      await task()
      if (refresh && valid()) {
        root.inert = false
        await load({ background: Boolean(library) })
      } else if (valid()) status.replaceChildren()
    } catch (error) {
      if (valid()) status.replaceChildren(feedback('error', error.message), action('Volver a consultar', reload))
    } finally {
      busy = false
      root.inert = false
    }
  }
  const change = (source, operation, number, confirm = false) => run('Actualizando biblioteca…', async () => {
    await api(token, '/' + source.id, 'PATCH', { action: operation, number, confirm })
    invalidateLibraryCache(company)
  }, true)
  const reload = () => {
    if (busy || !valid()) return
    return load({ background: Boolean(library) })
  }
  const tools = block('space-filters')
  tools.append(field('Buscar', search), field('Categoría', category), field('Ordenar', sort), action('Actualizar', reload))
  if (!destination) {
    const toggle = action('Papelera', () => {
      trash = !trash
      toggle.textContent = trash ? 'Volver a la biblioteca' : 'Papelera'
      draw()
    })
    tools.append(toggle)
  }
  const summary = block('space-panel')
  root.append(summary, tools, status, body)
  function applyLibrary(result) {
    library = result
    const { sources } = library
    const selected = category.value
    category.replaceChildren(new Option('Todas', ''))
    for (const c of new Set(sources.map(s => s.category))) category.append(new Option(c, c))
    if (sources.some(s => s.category === selected)) category.value = selected
    summary.replaceChildren()
    if (library.storage_configured === false) {
      summary.append(feedback('info', 'Puedes consultar la biblioteca. Para guardar, abrir o descargar archivos, contacta con Administración.'))
    }
    if (!destination) capacity(summary, library.summary, [
      ['Mis fuentes activas', sources.filter(s => !s.trash_until).length],
      ['Mis versiones', sources.reduce((n, s) => n + s.versions.length, 0)],
    ])
    draw()
  }
  async function load({ background = false } = {}) {
    const requestId = ++loadId
    const epoch = cacheKey ? libraryCacheEpochs.get(cacheKey) || 0 : 0
    status.replaceChildren(background ? small('Actualizando en segundo plano…') : progress('Consultando tus fuentes…'))
    try {
      const result = await fetchLibrary(token, cacheKey)
      if (!valid() || requestId !== loadId || (cacheKey && epoch !== (libraryCacheEpochs.get(cacheKey) || 0))) return false
      applyLibrary(result)
      status.replaceChildren()
      return true
    } catch (error) {
      if (!valid() || requestId !== loadId || (cacheKey && epoch !== (libraryCacheEpochs.get(cacheKey) || 0))) return false
      if (library) {
        status.replaceChildren(feedback('info', 'No se pudo actualizar la biblioteca; se mantienen los datos mostrados.'),
          action('Reintentar', reload))
      } else {
        status.replaceChildren(feedback('error', error.message), action('Volver a consultar', reload))
      }
      return false
    }
  }
  function draw() {
    if (!library) return
    const list = library.sources.filter(s => Boolean(s.trash_until) === trash &&
      s.name.toLowerCase().includes(search.value.trim().toLowerCase()) && (!category.value || s.category === category.value))
    if (sort.value === 'Nombre') list.sort((a, b) => a.name.localeCompare(b.name))
    const total = s => s.versions.reduce((n, v) => n + v.bytes, 0)
    if (sort.value === 'Tamaño') list.sort((a,b) => total(b) - total(a))
    body.replaceChildren()
    if (!list.length) body.append(small(trash ? 'No hay fuentes en la papelera con estos filtros.' :
      'Sin coincidencias. Para guardar tu primera fuente, importa una tabla desde Datos Lineal.'))
    for (const s of list) {
      const row = el('article', 'space-source')
      const head = block('space-row space-between')
      head.append(el('h3', '', s.name), el('span', 'company-status', s.category + ' · ' + size(total(s))))
      row.append(head, small(s.description), small('Creación ' + date(s.created_at) + ' · Modificación ' + date(s.updated_at)))
      if (trash) {
        row.append(small('Recuperable hasta ' + date(s.trash_until)))
        if (library.can_write) {
          const actions = block()
          actions.append(action('Restaurar', () => change(s, 'restore'), true))
          if (library.storage_configured !== false) actions.append(action('Eliminar definitivamente', () => {
            if (window.confirm('¿Eliminar para siempre «' + s.name + '» y todas sus versiones?')) change(s, 'purge', undefined, true)
          }))
          row.append(actions)
        }
      } else {
        const history = selectInput('version', s.versions.map(v => ({ value: String(v.number),
          label: 'V' + v.number + (v.number === s.current_version ? ' · actual' : '') + ' · ' + date(v.saved_at) })), String(s.current_version))
        const detail = block('space-panel')
        row.append(field('Historial de versiones', history), detail)
        function select() {
          const v = s.versions.find(item => item.number === Number(history.value))
          const info = v.info
          const path = '/' + s.id + '/' + v.number
          const actions = block()
          const open = target => run('Recuperando y verificando la tabla…', async () => {
            const module = destination === 'Proyectado' ? 'projected' : 'shared'
            const copy = await api(token, path + '/open?module=' + module, 'POST')
            if (!valid()) return
            copy.company_id = company
            setActiveDataset(copy)
            if (opened) opened(copy)
            else navigate(target)
          })
          const download = original => run('Descargando…', () => downloadFile(base + path + '/download?original=' + original,
            { token, method: 'GET', filename: 'arex-v' + v.number + '.' + (original ? info.original_format : info.artifact_format) }))
          const more = el('details')
          more.append(el('summary', '', 'Información y columnas'), small(info.columns.join(' · ')))
          if (info.input_version) more.append(small('Origen ' + JSON.stringify(info.input_version)))
          if (info.parameters) more.append(small('Parámetros ' + JSON.stringify(info.parameters)))
          detail.replaceChildren(small([info.google_data || info.drive ? 'Copia independiente en AREX · ' + info.origin : info.origin, num(info.rows) + ' filas', info.columns.length + ' columnas',
            info.artifact_format.toUpperCase(), size(v.bytes)].join(' · ')), more, actions)
          if (v.state === 'ready' && library.storage_configured !== false) {
            actions.append(action(destination ? 'Abrir en ' + destination : 'Abrir en Datos Lineal', () => open('datos-lineal'), true))
            if (!destination) {
              actions.append(action('Enviar a Proyectado', () => open('proyectado')), action('Descargar tabla', () => download(false)))
              if (info.original_format) actions.append(action('Descargar original', () => download(true)))
            }
          } else if (v.state !== 'ready') detail.prepend(feedback('error', 'La copia requiere revisión de integridad.'))
          if (library.can_write && !destination) {
            if (v.number !== s.current_version) {
              if (v.state === 'ready') actions.append(action('Recuperar esta versión', () => change(s, 'activate', v.number)))
              if (library.storage_configured !== false) actions.append(action('Eliminar versión', () => {
                if (confirm('¿Eliminar definitivamente la versión ' + v.number + '?')) change(s, 'remove_version', v.number, true)
              }))
            }
            actions.append(action('Editar información', () => editor(row, token, { source: s, metadata: true, done: reload })))
            if (library.storage_configured !== false && getActiveDataset()) actions.append(action('Guardar nueva versión', () => editor(row, token,
              { source: s, dataset: getActiveDataset(), update: true, done: reload })))
            actions.append(action('Mover a papelera', () => {
              if (confirm('¿Mover a papelera durante ' + library.summary.trash_days + ' días?')) change(s, 'trash')
            }))
          }
        }
        history.onchange = select
        select()
      }
      body.append(row)
    }
  }
  search.oninput = category.onchange = sort.onchange = draw
  const cached = cacheKey ? libraryCache.get(cacheKey) : null
  if (cached?.library) {
    applyLibrary(cached.library)
    if (Date.now() - cached.fetchedAt >= libraryCacheTtl) void load({ background: true })
  } else void load()
}

export function spacePicker(container, token, destination, opened) {
  const panel = el('details', 'company-panel space-panel')
  panel.append(el('summary', '', destination === 'Proyectado' ? 'Buscar datos en Mi Espacio' : 'Buscar en Mi Espacio'))
  panel.ontoggle = () => {
    if (!panel.open || panel.childElementCount > 1) return
    catalog(panel, token, destination, opened)
  }
  container.append(panel)
}

export function renderSpace(container, token) {
  const title = el('header', 'data-native-heading')
  title.append(el('p', 'data-native-eyebrow', 'AREX · BIBLIOTECA PRIVADA'), el('h1', '', 'Mi Espacio'))
  const panel = pane('Mis fuentes', 'Solo tú puedes abrir estas copias. La cuota es compartida por la empresa.')
  container.replaceChildren(title, panel)
  if (!getActiveCompanyId()) panel.append(small('Necesitas una empresa activa para usar la biblioteca.'))
  else {
    drivePanel(container, token, 'Datos Lineal', () => navigate('datos-lineal'), null, { library: true })
    container.append(panel)
    catalog(panel, token)
  }
}

export function renderStorage(container, token) {
  const title = el('header', 'data-native-heading')
  title.append(el('p', 'data-native-eyebrow', 'AREX · ADMINISTRACIÓN'), el('h1', '', 'Almacenamiento'))
  const panel = pane('Capacidad del sistema', 'Límite lógico compartido. 1 GB equivale a 1.000.000.000 bytes.')
  container.replaceChildren(title, panel)
  if (getCompanyContext().globalRole?.codigo !== 'superadmin_arex') {
    panel.append(feedback('error', 'Acceso restringido a la administración global.'))
    return
  }
  const status = block()
  const report = block('space-panel')
  panel.append(status, report)
  async function refresh(body) {
    status.replaceChildren(progress('Consultando el consumo…'))
    report.inert = true
    try {
      const data = await api(token, '/admin/storage', body ? 'PUT' : 'GET', body)
      if (!panel.isConnected) return
      report.replaceChildren()
      status.replaceChildren()
      const { settings: s, companies, metrics } = data
      if (data.storage_configured === false) report.append(feedback('error',
        'Falta configurar el almacenamiento privado. Revisa el proveedor y las credenciales de R2 en el servidor.'))
      const committed = companies.reduce((n, c) => n + c.assigned + c.extra, 0)
      capacity(report, { ...s, quota: s.capacity, used: data.all_used, reserved: data.all_reserved },
        [['Comprometida', size(committed)], ['Empresas', companies.length]])
      if (committed > s.capacity) report.append(feedback('info', 'Las cuotas comprometidas superan la capacidad global.'))
      report.append(small('Última conciliación ' + (s.last_scan ? date(s.last_scan) : 'pendiente') +
        ' · Incidencias ' + s.anomalies + ' · Transferencias fallidas acumuladas ' + data.failures))
      const limits = (root, company) => {
        const form = el('form', 'space-filters')
        const input = (name, value, min, max, step = '1') => {
          const node = textInput({ name, value, min, max, type: 'number', required: true })
          node.step = step
          return node
        }
        const quota = input('quota', (company?.assigned ?? s.capacity) / gb, 1e-9, 4000000, 'any')
        const extra = input('extra', (company?.extra ?? 0) / gb, 0, 4000000, 'any')
        const warning = input('warning', s.warning, 1, 98)
        const critical = input('critical', s.critical, 2, 99)
        form.append(field(company ? 'Cuota en GB' : 'Límite global en GB', quota))
        if (company) form.append(field('Extra en GB', extra))
        else form.append(field('Preventivo %', warning), field('Crítico %', critical))
        form.append(action('Aplicar límites', null, true, { type: 'submit' }))
        form.onsubmit = event => {
          event.preventDefault()
          if (confirm('¿Actualizar la capacidad? Si es inferior al consumo, se bloquearán nuevas escrituras.')) {
            void refresh({ company_id: company?.company_id, capacity: Math.round(Number(quota.value) * gb),
              extra: Math.round(Number(extra.value) * gb), warning: Number(warning.value), critical: Number(critical.value) })
          }
        }
        root.append(form)
      }
      limits(report)
      for (const company of companies) {
        const users = metrics.filter(m => m.company_id === company.company_id)
        const total = key => users.reduce((n,m) => n + m[key], 0)
        const row = el('details', 'space-source')
        row.append(el('summary', '', 'Empresa ' + company.company_id + ' · ' + size(total('used')) +
          ' de ' + size(company.assigned + company.extra)))
        row.append(small('Plan ' + company.plan + ' · ' + company.subscription + ' · Reservas ' + size(total('reserved')) +
          ' · ' + total('sources') + ' fuentes · ' + total('versions') + ' versiones · ' + total('failures') + ' pendientes de revisión'))
        if (total('used') + total('reserved') >= company.assigned + company.extra) row.append(feedback('error', 'Escrituras bloqueadas por cuota.'))
        limits(row, company)
        for (const u of users) row.append(small('Usuario ' + u.owner_id + ' · ' + size(u.used) +
          ' · ' + u.sources + ' fuentes · ' + u.versions + ' versiones'))
        report.append(row)
      }
    } catch (error) {
      status.replaceChildren(feedback('error', error.message))
    } finally {
      report.inert = false
    }
  }
  void refresh()
}
