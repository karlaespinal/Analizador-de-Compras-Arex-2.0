import { renderNativeModule } from '../modules/module-registry.js?v=20261220-phase6-mdm'
import { renderArexPage } from '../modules/arex-page.js'
import { renderArexChat } from '../modules/arex-chat.js?v=20261215-arex-voice'
import { getActiveCompany } from '../services/company-context.js'

function element(tagName, className = '', text = '') {
  const node = document.createElement(tagName)
  if (className) node.className = className
  if (text) node.textContent = text
  return node
}

const SIDEBAR_STORAGE_KEY = 'arex-native-sidebar-visible'

function readSidebarVisibility() {
  try { return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) !== 'false' } catch { return true }
}

const navigationGroups = [
  { label: 'Principal', items: [
    ['dashboard', 'Dashboard', 'Resumen ejecutivo de compras e inventario.'],
    ['consolidacion-datos', 'Consolidación de Datos', 'Ingesta y perfilado inicial de fuentes empresariales.'],
    ['datos-lineal', 'Datos lineal', 'Carga y exploración del conjunto de datos.'],
    ['tablas-relacionadas', 'Tablas relacionadas', 'Relaciones, navegación y vistas de datos SQL.'],
    ['en-vivo', 'En vivo', 'Seguimiento de señales comerciales.'],
    ['proyectado', 'Proyectado', 'Planificación y sugerencias de compra.'],
  ] },
  { label: 'Operación', items: [
    ['vendedores', 'Vendedores', 'Análisis de vendedores y proveedores.'],
    ['edicion-datos', 'Edición de datos', 'Preparación y transformación de datos.'],
    ['integracion-datos', 'Integración de datos', 'Combinación y diagnóstico de fuentes.'],
    ['analisis-ofertas', 'Análisis de ofertas', 'No se localizó un módulo equivalente en la auditoría.'],
    ['reportes', 'Presentaciones y reportes', 'Informes y presentaciones ejecutivas.'],
  ] },
  { label: 'Administración', items: [
    ['usuarios', 'Usuarios y empresas', 'Gestión de acceso y contexto empresarial.'],
    ['configuraciones', 'Configuraciones', 'Ajustes de apariencia, Proyectado y conexiones de base de datos.'],
  ] },
  { label: 'Inteligencia', items: [
    ['arex-ia', 'AREX IA', 'Asistente analítico de AREX.'],
  ] },
]

const knownRoutes = new Map(navigationGroups.flatMap((group) => group.items.map(([route, label, description]) => [route, { route, label, description }])))

function renderPageContent(route, apiStatus, accessToken) {
  const content = element('section', 'page-content')
  if (renderNativeModule(route, content, accessToken)) return content
  if (route === 'arex-ia') {
    renderArexPage(content)
    return content
  }
  if (route === 'dashboard') {
    content.append(
      element('p', 'page-eyebrow', 'AREX 2.0 · ESPACIO DE TRABAJO'),
      element('h1', 'page-title', 'Dashboard'),
      element('p', 'page-intro', 'La interfaz HTML, CSS y JavaScript se está migrando por módulos. Esta vista no muestra indicadores hasta conectarse al flujo analítico nativo.'),
    )
    const statusCard = element('section', 'native-status-card')
    statusCard.append(element('span', 'status-card-mark', '✓'), element('div', '', ''))
    const statusCopy = statusCard.querySelector('div')
    statusCopy.append(element('h2', '', 'Sesión autenticada'), element('p', '', 'Supabase ha validado la sesión de este usuario. No se muestran datos analíticos ficticios.'))
    content.append(statusCard)
    return content
  }

  const module = knownRoutes.get(route)
  const title = module?.label ?? 'Módulo'
  const description = module?.description ?? 'Sección de AREX.'
  content.append(element('p', 'page-eyebrow', 'AREX 2.0 · MÓDULO'), element('h1', 'page-title', title), element('p', 'page-intro', description))
  const card = element('section', 'native-status-card')
  const mark = element('span', 'status-card-mark status-card-mark--pending', route === 'analisis-ofertas' ? '!' : '…')
  const copy = element('div')
  copy.append(
    element('h2', '', route === 'analisis-ofertas' ? 'Funcionalidad fuente no localizada' : 'Migración nativa pendiente'),
    element('p', '', route === 'analisis-ofertas'
      ? 'La auditoría no encontró una implementación de análisis comparativo de ofertas en la aplicación heredada; no se presenta una pantalla simulada.'
      : 'Este módulo aún no se ha portado a la aplicación HTML/CSS/JavaScript. La versión heredada y la interfaz React temporal se conservan durante la migración.'),
  )
  card.append(mark, copy)
  if (apiStatus !== 'online') card.append(element('p', 'module-note', 'La API no respondió; configura la URL de FastAPI en frontend/native/config.js.'))
  content.append(card)
  return content
}

export function renderAppShell(root, { route, user, accessToken, apiStatus, theme, notice, companyContext, onNavigate, onToggleTheme, onSignOut }) {
  const shell = element('div', 'app-shell')
  const sidebar = element('aside', 'sidebar')
  const brand = element('div', 'brand-lockup')
  brand.append(element('span', 'brand-mark', 'A'))
  const brandCopy = element('span', 'brand-copy')
  brandCopy.append(element('strong', '', 'AREX'), element('small', '', 'INTELLIGENCE'))
  const sidebarToggle = element('button', 'sidebar-toggle')
  sidebarToggle.type = 'button'
  sidebarToggle.setAttribute('role', 'switch')
  const updateSidebarVisibility = (visible) => {
    shell.classList.toggle('app-shell--sidebar-hidden', !visible)
    sidebarToggle.setAttribute('aria-checked', String(visible))
    sidebarToggle.setAttribute('aria-label', visible ? 'Ocultar menú lateral' : 'Mostrar menú lateral')
    sidebarToggle.title = visible ? 'Ocultar menú lateral' : 'Mostrar menú lateral'
  }
  updateSidebarVisibility(readSidebarVisibility())
  sidebarToggle.addEventListener('click', () => {
    const visible = sidebarToggle.getAttribute('aria-checked') !== 'true'
    updateSidebarVisibility(visible)
    try { window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(visible)) } catch { /* La preferencia sigue activa durante esta vista. */ }
  })
  brand.append(brandCopy, sidebarToggle)

  const workspace = element('div', 'workspace-chip')
  workspace.append(element('span', 'workspace-avatar', user.email?.slice(0, 1).toUpperCase() || 'A'))
  const account = element('span', 'workspace-copy')
  const activeCompany = getActiveCompany()
  const activeRole = activeCompany?.role_name || companyContext?.globalRole?.nombre || ''
  account.append(
    element('strong', '', 'Cuenta autenticada'),
    element('small', '', companyContext?.loading ? 'Cargando contexto empresarial…'
      : activeCompany ? `Empresa activa: ${activeCompany.nombre_comercial || activeCompany.nombre}`
        : companyContext?.error ? 'Contexto empresarial no disponible' : 'Sin empresa activa'),
  )
  if (activeRole) account.append(element('small', '', `Rol: ${activeRole}`))
  workspace.append(account)

  const nav = element('nav', 'primary-nav')
  nav.setAttribute('aria-label', 'Navegación principal')
  for (const group of navigationGroups) {
    const groupNode = element('section', 'nav-group')
    groupNode.append(element('h2', 'nav-group-label', group.label))
    for (const [path, label] of group.items) {
      const link = element('a', `nav-link${route === path ? ' nav-link--active' : ''}`, label)
      link.href = `#/` + path
      if (route === path) link.setAttribute('aria-current', 'page')
      link.addEventListener('click', (event) => {
        event.preventDefault()
        onNavigate(path)
      })
      groupNode.append(link)
    }
    nav.append(groupNode)
  }
  const sidebarFooter = element('div', 'sidebar-footer')
  const connection = element('div', `connection-indicator connection-indicator--${apiStatus}`)
  connection.append(element('span', 'connection-dot'), element('span', '', apiStatus === 'checking' ? 'Comprobando API' : apiStatus === 'online' ? 'API conectada' : 'API sin conexión'))
  sidebarFooter.append(connection, element('p', '', 'Interfaz nativa en migración gradual.'))
  sidebar.append(brand, workspace, nav, sidebarFooter)

  const mainColumn = element('div', 'main-column')
  const topbar = element('header', 'topbar')
  const breadcrumb = element('div', 'breadcrumbs')
  breadcrumb.append(element('span', '', 'AREX'), element('span', 'breadcrumb-separator', '/'), element('strong', '', knownRoutes.get(route)?.label ?? 'Dashboard'))
  const actions = element('div', 'topbar-actions')
  const themeButton = element('button', 'icon-button', theme === 'dark' ? '☼' : '◐')
  themeButton.type = 'button'
  themeButton.title = theme === 'dark' ? 'Activar modo claro' : 'Activar modo oscuro'
  themeButton.setAttribute('aria-label', themeButton.title)
  themeButton.addEventListener('click', onToggleTheme)
  const displayName = [user.user_metadata?.full_name, user.user_metadata?.name, user.user_metadata?.display_name, user.name]
    .find((name) => typeof name === 'string' && name.trim())?.trim() || 'Usuario'
  const accountName = element('span', 'account-email', displayName)
  const signOutButton = element('button', 'sign-out-button', 'Cerrar sesión')
  signOutButton.type = 'button'
  signOutButton.addEventListener('click', onSignOut)
  actions.append(themeButton, accountName, signOutButton)
  topbar.append(breadcrumb, actions)
  mainColumn.append(topbar)
  if (notice) {
    const feedback = element('p', `shell-feedback shell-feedback--${notice.kind === 'error' ? 'error' : 'success'}`, notice.message)
    feedback.setAttribute('role', notice.kind === 'error' ? 'alert' : 'status')
    mainColumn.append(feedback)
  }
  mainColumn.append(renderPageContent(route, apiStatus, accessToken))
  const chatHost = element('div', 'arex-native-host')
  shell.append(sidebar, mainColumn, chatHost)
  root.replaceChildren(shell)
  renderArexChat(chatHost, accessToken, user.id)
}
