import { createGlobalDirectory } from './global-directory.js'
import { button, element, feedback, field, selectInput, textInput } from '../core/dom.js'
import { requestApi } from '../services/api-client.js'
import { getActiveCompany, getCompanyContext, loadCompanyContext, setActiveCompany } from '../services/company-context.js'
import { getActiveCompanyId } from '../services/active-company.js'

const ROLE_OPTIONS = [
  { value: 'admin_empresa', label: 'Administrador de empresa' },
  { value: 'analista', label: 'Analista' },
  { value: 'usuario_estandar', label: 'Usuario estándar' },
]
const PAGE_SIZE = 10
let state

function emptyState(token) {
  return {
    token, container: null, members: null, membersCompanyId: '', memberController: null,
    membersLoading: false, memberError: '', notice: '', busy: false, search: '', page: 0,
    pendingRoles: new Map(), email: '', roleCode: 'analista', dialogs: new Set(),
  }
}

function createSummaryCard(label, value, note = '') {
  const card = element('article', 'company-summary-card')
  card.append(element('span', 'company-summary-label', label), element('strong', 'company-summary-value', value))
  if (note) card.append(element('small', 'company-summary-note', note))
  return card
}

function showConfirmation(current, title, message, confirmLabel) {
  return new Promise((resolve) => {
    const dialog = element('dialog', 'company-confirm-dialog')
    const heading = element('h2', '', title)
    const copy = element('p', '', message)
    const actions = element('div', 'company-dialog-actions')
    const cancel = button('Cancelar', 'data-native-button data-native-button--outline', () => dialog.close('cancel'))
    const confirm = button(confirmLabel, 'data-native-button', () => dialog.close('confirm'))
    confirm.classList.add('company-button--primary')
    actions.append(cancel, confirm)
    dialog.append(heading, copy, actions)
    dialog.addEventListener('close', () => {
      current.dialogs.delete(dialog)
      dialog.remove()
      resolve(dialog.returnValue === 'confirm')
    }, { once: true })
    current.dialogs.add(dialog)
    document.body.append(dialog)
    dialog.showModal()
  })
}

function activeMembers(current) {
  const response = current.members
  if (!response?.can_manage || !response.summary) return null
  return response.summary
}

function renderCompaniesList(current, companies, activeCompany, globalAdmin) {
  const section = element('section', 'company-panel')
  const header = element('div', 'company-panel-header')
  const title = element('div')
  title.append(element('h2', '', globalAdmin ? 'Todas las empresas' : 'Mis empresas'),
    element('p', '', globalAdmin ? 'Selecciona una empresa para gestionar sus membresías.' : 'Solo se muestran tus membresías activas.'))
  header.append(title, element('span', 'company-panel-kicker', `${companies.length} ${companies.length === 1 ? 'empresa autorizada' : 'empresas autorizadas'}`))
  section.append(header)
  const list = element('div', 'company-membership-list')
  for (const company of companies) {
    const isActive = company.id === activeCompany?.id
    const row = element('article', `company-membership${isActive ? ' company-membership--active' : ''}`)
    const identity = element('div', 'company-membership-identity')
    identity.append(element('strong', '', company.nombre_comercial || company.nombre), element('small', '', company.pais || ''))
    const meta = element('div', 'company-membership-meta')
    if (company.role_code !== 'superadmin_arex') {
      meta.append(element('span', 'company-role-badge', 'Tu rol · ' + (company.role_name || company.role_code || 'Miembro')))
    }
    meta.append(element('span', 'company-status company-status--active', 'Activa'))
    const action = button(
      isActive ? 'Empresa activa' : 'Cambiar empresa',
      `data-native-button${isActive ? ' data-native-button--outline' : ' company-button--primary'}`,
      () => setActiveCompany(company.id),
      { disabled: current.busy || isActive },
    )
    row.append(identity, meta, action)
    list.append(row)
  }
  section.append(list)
  return section
}

function renderSummary(current, activeCompany) {
  const section = element('section', 'company-summary-section')
  section.append(element('h2', 'company-section-title', 'Resumen'))
  const summary = activeMembers(current)
  const values = summary ? [
    [summary.total_members, 'miembros registrados'],
    [summary.active_users, 'membresías activas'],
    [summary.inactive_users, 'membresías inactivas'],
    [summary.administrators, 'administradores activos'],
    [summary.analysts, 'analistas activos'],
  ] : null
  const cards = element('div', 'company-summary-grid')
  cards.append(createSummaryCard('Empresa activa', activeCompany?.nombre_comercial || activeCompany?.nombre || 'Sin empresa seleccionada', activeCompany?.role_code === 'superadmin_arex' ? 'Acceso global' : activeCompany?.role_name || 'Contexto empresarial'))
  const labels = ['Total de miembros', 'Usuarios activos', 'Usuarios inactivos', 'Administradores', 'Analistas']
  labels.forEach((label, index) => {
    const [value, note] = values?.[index] ?? ['—', 'Visible para administradores']
    cards.append(createSummaryCard(label, value, note))
  })
  section.append(cards)
  return section
}

function loadMembers(current, companyId, { renderPage = true } = {}) {
  current.memberController?.abort()
  const controller = new AbortController()
  current.memberController = controller
  current.members = null
  current.membersCompanyId = companyId
  current.membersLoading = true
  current.memberError = ''
  if (renderPage) render(current.container)
  void requestApi(`/api/v1/companies/${encodeURIComponent(companyId)}/members`, {
    token: current.token, signal: controller.signal, companyId,
  }).then((result) => {
    if (state !== current || controller.signal.aborted || getActiveCompanyId() !== companyId) return
    current.members = result
  }).catch((error) => {
    if (state !== current || controller.signal.aborted) return
    current.memberError = error instanceof Error ? error.message : 'No se pudieron consultar los miembros autorizados.'
  }).finally(() => {
    if (state !== current || controller.signal.aborted || current.memberController !== controller) return
    current.membersLoading = false
    render(current.container)
  })
}

function filteredMembers(current) {
  const query = current.search.trim().toLocaleLowerCase()
  const members = current.members?.members ?? []
  return members.filter((member) => !query || [member.name, member.email, member.role_name, member.active ? 'activo' : 'inactivo']
    .some((value) => String(value ?? '').toLocaleLowerCase().includes(query)))
}

function renderMemberTable(current) {
  const members = filteredMembers(current)
  const pageCount = Math.max(1, Math.ceil(members.length / PAGE_SIZE))
  current.page = Math.min(current.page, pageCount - 1)
  const visible = members.slice(current.page * PAGE_SIZE, (current.page + 1) * PAGE_SIZE)
  const wrapper = element('div', 'company-table-wrap')
  const table = element('table', 'company-members-table')
  const head = document.createElement('thead')
  const header = document.createElement('tr')
  for (const label of ['Nombre', 'Correo electrónico', 'Rol', 'Estado', 'Incorporación', 'Acciones']) {
    const cell = element('th', '', label)
    cell.scope = 'col'
    header.append(cell)
  }
  head.append(header)
  const body = document.createElement('tbody')
  if (!visible.length) {
    const row = document.createElement('tr')
    const cell = element('td', 'company-table-empty', members.length ? 'No hay miembros en esta página.' : 'No se encontraron miembros.')
    cell.colSpan = 6
    row.append(cell)
    body.append(row)
  }
  for (const member of visible) {
    const row = document.createElement('tr')
    row.append(element('td', 'company-member-name', member.name || '—'))
    row.append(element('td', 'company-member-email', member.email || '—'))
    const roleCell = document.createElement('td')
    const actions = element('td', 'company-member-actions')
    if (current.members.can_manage) {
      const selectedRole = current.pendingRoles.get(member.user_id) ?? member.role_code
      const saveRole = button('Guardar rol', 'company-table-action', () => {
        const roleCode = current.pendingRoles.get(member.user_id) ?? member.role_code
        if (roleCode !== member.role_code) void updateMember(current, member, roleCode, member.active)
      }, { disabled: current.busy || !member.email || selectedRole === member.role_code })
      const role = selectInput('role_code', ROLE_OPTIONS, selectedRole)
      role.disabled = current.busy
      role.setAttribute('aria-label', `Rol de ${member.name}`)
      role.addEventListener('change', () => {
        current.pendingRoles.set(member.user_id, role.value)
        saveRole.disabled = current.busy || !member.email || role.value === member.role_code
      })
      roleCell.append(role)
      const toggle = button(member.active ? 'Desactivar' : 'Activar', 'company-table-action', () => {
        void updateMember(current, member, member.role_code, !member.active)
      }, { disabled: current.busy || !member.email })
      actions.append(saveRole, toggle)
    } else {
      roleCell.textContent = member.role_name || '—'
      actions.textContent = 'Solo lectura'
    }
    row.append(roleCell)
    const status = element('td')
    status.append(element('span', `company-status${member.active ? ' company-status--active' : ' company-status--inactive'}`, member.active ? 'Activa' : 'Inactiva'))
    row.append(status)
    const date = member.joined_at ? new Date(member.joined_at) : null
    row.append(element('td', '', date && !Number.isNaN(date.valueOf()) ? date.toLocaleDateString('es-CL') : '—'))
    row.append(actions)
    body.append(row)
  }
  table.append(head, body)
  wrapper.append(table)
  const footer = element('div', 'company-table-footer')
  footer.append(element('span', '', `${members.length} ${members.length === 1 ? 'miembro' : 'miembros'}`))
  const pagination = element('div', 'company-pagination')
  pagination.append(
    button('Anterior', 'company-table-action', () => { current.page -= 1; render(current.container) }, { disabled: current.page <= 0 }),
    element('span', '', `Página ${current.page + 1} de ${pageCount}`),
    button('Siguiente', 'company-table-action', () => { current.page += 1; render(current.container) }, { disabled: current.page >= pageCount - 1 }),
  )
  footer.append(pagination)
  return { wrapper, footer }
}

async function updateMember(current, member, roleCode, active) {
  const companyId = current.membersCompanyId
  if (state !== current || getActiveCompanyId() !== companyId || current.busy) return
  const action = !active ? 'desactivar a' : member.active ? 'actualizar el rol de' : 'reactivar a'
  const approved = await showConfirmation(current,
    active ? 'Confirmar cambios de acceso' : 'Desactivar membresía',
    `¿Confirmas ${action} ${member.name} en ${getActiveCompany()?.nombre ?? 'esta empresa'}? La cuenta global de Supabase no será eliminada.`,
    'Confirmar',
  )
  if (!approved || state !== current || getActiveCompanyId() !== companyId) return
  current.busy = true
  current.notice = ''
  current.memberError = ''
  render(current.container)
  try {
    await requestApi(`/api/v1/companies/${encodeURIComponent(companyId)}/members`, {
      method: 'PATCH', token: current.token, companyId,
      body: { email: member.email, role_code: roleCode, active },
    })
    current.notice = active ? 'Se actualizaron los permisos de la membresía.' : 'La membresía fue desactivada; la cuenta global permanece intacta.'
    current.pendingRoles.delete(member.user_id)
    current.members = null
    loadMembers(current, companyId, { renderPage: false })
  } catch (error) {
    if (state === current) current.memberError = error instanceof Error ? error.message : 'No se pudieron guardar los permisos.'
  } finally {
    if (state === current) {
      current.busy = false
      render(current.container)
    }
  }
}

function renderManagement(current, company) {
  const section = element('section', 'company-panel company-management')
  const header = element('div', 'company-panel-header')
  const title = element('div')
  title.append(element('h2', '', 'Gestión de usuarios'), element('p', '', `Miembros y permisos de ${company.nombre_comercial || company.nombre}.`))
  header.append(title)
  if (current.members?.can_manage) header.append(element('span', 'company-panel-kicker', 'Administración autorizada'))
  section.append(header)

  if (!current.membersLoading && !current.members && !current.memberError) loadMembers(current, company.id, { renderPage: false })
  if (current.membersLoading) section.append(feedback('info', 'Cargando los miembros autorizados…'))
  if (current.memberError) {
    section.append(feedback('error', current.memberError))
    if (!current.members) section.append(button('Reintentar consulta', 'data-native-button data-native-button--outline', () => loadMembers(current, company.id)))
  }
  if (current.notice) section.append(feedback('success', current.notice))
  if (!current.members) return section

  if (!current.members.can_manage) {
    section.append(feedback('info', 'Tu rol permite consultar solo tu propia membresía. Un administrador de empresa puede ver y administrar el equipo.'))
  }
  const tools = element('div', 'company-member-tools')
  const search = textInput({ name: 'member-search', value: current.search, placeholder: 'Buscar en los miembros autorizados', maxLength: 120 })
  search.setAttribute('aria-label', 'Buscar miembros de esta empresa')
  tools.append(search)
  section.append(tools)
  const tableRegion = element('div', 'company-table-region')
  const table = renderMemberTable(current)
  tableRegion.append(table.wrapper, table.footer)
  search.addEventListener('input', () => {
    current.search = search.value
    current.page = 0
    const updated = renderMemberTable(current)
    tableRegion.replaceChildren(updated.wrapper, updated.footer)
  })
  section.append(tableRegion)

  if (current.members.can_manage) {
    const formSection = element('section', 'company-add-member')
    formSection.append(element('h3', '', 'Agregar a esta empresa'), element('p', '', 'Solo se puede incorporar una cuenta AREX existente con correo confirmado. No se buscan cuentas fuera del flujo autorizado por Supabase.'))
    const form = document.createElement('form')
    form.className = 'company-add-form'
    const email = textInput({ name: 'email', value: current.email, type: 'email', placeholder: 'nombre@empresa.com', required: true, maxLength: 254, autocomplete: 'email' })
    email.addEventListener('input', () => { current.email = email.value })
    const role = selectInput('role_code', ROLE_OPTIONS, current.roleCode)
    role.addEventListener('change', () => { current.roleCode = role.value })
    const submit = button(current.busy ? 'Procesando…' : 'Agregar miembro', 'data-native-button company-button--primary', null, { type: 'submit', disabled: current.busy })
    form.append(field('Correo electrónico', email), field('Rol permitido', role), submit)
    form.addEventListener('submit', (event) => {
      event.preventDefault()
      if (form.reportValidity()) void addMember(current, email.value, role.value)
    })
    formSection.append(form)
    section.append(formSection)
  }
  return section
}

async function addMember(current, email, roleCode) {
  const companyId = current.membersCompanyId
  if (state !== current || getActiveCompanyId() !== companyId || current.busy) return
  const approved = await showConfirmation(current,
    'Confirmar incorporación',
    `¿Agregar ${email.trim()} como ${ROLE_OPTIONS.find((role) => role.value === roleCode)?.label} a ${getActiveCompany()?.nombre ?? 'esta empresa'}?`,
    'Agregar miembro',
  )
  if (!approved || state !== current || getActiveCompanyId() !== companyId) return
  current.busy = true
  current.memberError = ''
  current.notice = ''
  render(current.container)
  try {
    await requestApi(`/api/v1/companies/${encodeURIComponent(companyId)}/members`, {
      method: 'POST', token: current.token, companyId,
      body: { email, role_code: roleCode },
    })
    current.email = ''
    current.notice = 'El usuario fue incorporado a esta empresa.'
    current.members = null
    loadMembers(current, companyId, { renderPage: false })
  } catch (error) {
    if (state === current) current.memberError = error instanceof Error ? error.message : 'No se pudo agregar el usuario.'
  } finally {
    if (state === current) {
      current.busy = false
      render(current.container)
    }
  }
}

function render(container) {
  const current = state
  if (!current) return
  current.container = container
  container.replaceChildren()
  const context = getCompanyContext()
  const isGlobal = context.loaded && !context.error && context.globalRole?.codigo === 'superadmin_arex'
  container.append(
    element('p', 'page-eyebrow', 'AREX 2.0 · ADMINISTRACIÓN'),
    element('h1', 'page-title', isGlobal ? 'Panel global de AREX' : 'Usuarios y empresas'),
    element('p', 'page-intro', isGlobal ? 'Superadministrador AREX · El bloqueo de una cuenta afecta a todas las empresas.' : 'Consulta tus empresas y administra las membresías según tus permisos.'),
  )

  if (!isGlobal) {
    current.directory?.dispose()
    current.directory = null
  }
  if (context.error) {
    container.append(feedback('error', `No se pudo cargar el contexto empresarial: ${context.error}`))
    container.append(button('Reintentar contexto', 'data-native-button', () => {
      void loadCompanyContext(context.userId, current.token, { force: true })
    }))
    return
  }
  if (!context.loaded) {
    container.append(feedback('info', context.loading ? 'Cargando empresas autorizadas…' : 'El contexto empresarial todavía no está disponible.'))
    return
  }
  if (isGlobal) {
    if (!current.directory) {
      current.directory = createGlobalDirectory(current.token,
        (...args) => showConfirmation(current, ...args),
        () => loadCompanyContext(context.userId, current.token, { force: true }))
    }
    container.append(current.directory.panel)
  }
  if (!context.companies.length) {
    container.append(feedback('info', 'Tu cuenta no tiene empresas activas. Solicita acceso a un administrador de empresa.'))
    return
  }

  const activeCompany = getActiveCompany()
  if (!activeCompany || current.membersCompanyId !== activeCompany.id) {
    current.memberController?.abort()
    current.members = null
    current.membersCompanyId = activeCompany?.id ?? ''
    current.memberError = ''
    current.notice = ''
  }
  container.append(renderCompaniesList(current, context.companies, activeCompany, isGlobal))
  container.append(renderSummary(current, activeCompany))
  if (activeCompany) container.append(renderManagement(current, activeCompany))
}

export function renderCompanies(container, token) {
  if (state && state.token !== token) disposeCompanies()
  if (!state) state = emptyState(token)
  state.token = token
  render(container)
}

export function disposeCompanies() {
  state?.directory?.dispose()
  state?.memberController?.abort()
  for (const dialog of state?.dialogs ?? []) dialog.close('cancel')
  state = undefined
}