import { button, element, feedback, textInput } from '../core/dom.js'
import { requestApi } from '../services/api-client.js'

const endpoint = '/api/v1/companies/global/users'
const pageSize = 10

function dateLabel(value) {
  return value ? new Date(value).toLocaleString('es', { dateStyle: 'medium', timeStyle: 'short' }) : '—'
}

export function createGlobalDirectory(token, confirmChange, refreshContext) {
  const panel = element('section', 'company-panel company-directory')
  const header = element('div', 'company-panel-header')
  const title = element('div')
  title.append(element('h2', '', 'Usuarios de AREX'), element('p', '', 'Todas las cuentas, incluidas las que aún no tienen empresa. Registros más recientes primero.'))
  const refresh = button('Actualizar', 'company-table-action', () => {
    void refreshContext()
    void load()
  })
  header.append(title, refresh)
  const status = element('div')
  status.setAttribute('aria-live', 'polite')
  const tools = element('div', 'company-member-tools')
  const search = textInput({ name: 'global-search', type: 'search', placeholder: 'Nombre, correo, empresa o rol', maxLength: 120 })
  search.setAttribute('aria-label', 'Buscar en todos los usuarios de AREX')
  tools.append(search)
  const region = element('div')
  panel.append(header, status, tools, region)
  let users = []
  let page = 0
  let busy = false
  let disposed = false

  function draw() {
    const query = search.value.trim().toLocaleLowerCase()
    const rows = users.filter(user => [user.name, user.email, ...user.memberships.flatMap(m => [m.company, m.role])]
      .some(value => String(value ?? '').toLocaleLowerCase().includes(query)))
    const pages = Math.max(1, Math.ceil(rows.length / pageSize))
    page = Math.min(page, pages - 1)
    const wrap = element('div', 'company-table-wrap')
    const table = element('table', 'company-members-table')
    const head = table.createTHead().insertRow()
    for (const label of ['Usuario', 'Empresa y rol', 'Registro', 'Último acceso', 'Estado', 'Acción']) {
      const th = element('th', '', label)
      th.scope = 'col'
      head.append(th)
    }
    const body = table.createTBody()
    for (const user of rows.slice(page * pageSize, (page + 1) * pageSize)) {
      const row = body.insertRow()
      const identity = row.insertCell()
      identity.append(element('strong', '', user.name || 'Sin nombre'), element('div', '', user.email || 'Sin correo'))
      const roles = row.insertCell()
      if (user.is_owner) roles.append(element('span', 'company-role-badge', 'Superadministrador AREX'))
      for (const m of user.memberships) {
        roles.append(element('div', '', m.company + ' · ' + m.role + (m.active ? '' : ' (inactiva)')))
      }
      if (!roles.childElementCount) roles.textContent = 'Sin empresa'
      row.insertCell().textContent = dateLabel(user.registered_at)
      row.insertCell().textContent = user.last_sign_in_at ? dateLabel(user.last_sign_in_at) : 'Sin accesos'
      const label = user.blocked ? 'Bloqueada' : user.confirmed ? 'Confirmada' : 'Sin confirmar'
      row.insertCell().append(element('span', 'company-status company-status--' +
        (user.blocked || !user.confirmed ? 'inactive' : 'active'), label))
      const action = row.insertCell()
      if (user.is_owner) action.textContent = 'Tu cuenta'
      else action.append(button(user.blocked ? 'Desbloquear' : 'Bloquear', 'company-table-action',
        () => void toggle(user), { disabled: busy }))
    }
    wrap.append(table)
    const footer = element('div', 'company-table-footer')
    const pagesBar = element('div', 'company-pagination')
    pagesBar.append(
      button('Anterior', 'company-table-action', () => { page--; draw() }, { disabled: page === 0 }),
      element('span', '', (page + 1) + ' / ' + pages),
      button('Siguiente', 'company-table-action', () => { page++; draw() }, { disabled: page + 1 >= pages }),
    )
    footer.append(element('span', '', rows.length + ' de ' + users.length + ' cuentas'), pagesBar)
    region.replaceChildren(rows.length ? wrap : feedback('info', 'No hay cuentas que mostrar.'), footer)
  }

  async function load(notice = '') {
    busy = refresh.disabled = true
    users = []
    region.replaceChildren()
    status.replaceChildren(feedback('info', 'Cargando directorio…'))
    try {
      const data = await requestApi(endpoint, { token, companyId: null })
      if (disposed) return
      users = data.users
      status.replaceChildren()
      if (notice) status.append(feedback('success', notice))
      busy = false
      draw()
    } catch (error) {
      if (!disposed) status.replaceChildren(feedback('error', error.message))
    } finally {
      busy = refresh.disabled = false
    }
  }

  async function toggle(user) {
    if (busy || disposed || user.is_owner) return
    const action = user.blocked ? 'Desbloquear' : 'Bloquear'
    const approved = await confirmChange(action + ' cuenta', '¿' + action + ' a ' +
      (user.email || user.name || user.id) + '? Este cambio afecta a todas sus empresas.', action)
    if (!approved || disposed || busy || !users.includes(user)) return
    busy = refresh.disabled = true
    draw()
    try {
      await requestApi(endpoint + '/' + encodeURIComponent(user.id) + '/block', {
        method: 'PATCH', token, companyId: null, body: { blocked: !user.blocked },
      })
      if (!disposed) await load(user.blocked ? 'Cuenta desbloqueada.' : 'Cuenta bloqueada.')
    } catch (error) {
      if (disposed) return
      busy = refresh.disabled = false
      status.replaceChildren(feedback('error', error.message))
      if (error.status === 401 || error.status === 403) {
        users = []
        region.replaceChildren()
      } else draw()
    }
  }

  search.addEventListener('input', () => { page = 0; draw() })
  void load()
  return { panel, dispose() { disposed = true; users = []; panel.replaceChildren() } }
}
