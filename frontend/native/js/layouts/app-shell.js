import { renderNativeModule } from '../modules/module-registry.js?v=20261220-phase6-mdm'
import { legalLinks } from '../components/legal-links.js'
import { renderArexPage } from '../modules/arex-page.js'
import { renderArexChat } from '../modules/arex-chat.js?v=20261215-arex-voice'
import { getActiveCompany } from '../services/company-context.js'
import { getAppearanceDraft } from '../services/appearance.js'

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
    ['mi-espacio', 'Mi Espacio', 'Biblioteca privada de datos y versiones.'],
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
    ['almacenamiento', 'Almacenamiento', 'Cuotas y consumo de almacenamiento.'],
    ['usuarios', 'Usuarios y empresas', 'Gestión de acceso y contexto empresarial.'],
    ['configuraciones', 'Configuraciones', 'Ajustes de apariencia, Proyectado y conexiones de base de datos.'],
  ] },
  { label: 'Inteligencia', items: [
    ['arex-ia', 'AREX IA', 'Asistente analítico de AREX.'],
  ] },
]

const advancedAnalysisRoutes = new Set([
  'consolidacion-datos', 'vendedores', 'edicion-datos', 'integracion-datos', 'analisis-ofertas', 'reportes',
])

const navigationIcons = {
  dashboard: 'M3 3h7v9H3z M14 3h7v5h-7z M3 16h7v5H3z M14 12h7v9h-7z',
  'consolidacion-datos': 'M3 4h18v16H3z M3 8h18 M3 12h18 M3 16h18',
  'mi-espacio': 'M3 6h7l2 2h9v12H3z M8 13h8 M8 16h5',
  almacenamiento: 'M3 5h18v6H3z M3 13h18v6H3z M6 8h1 M6 16h1',
  'datos-lineal': 'M3 4h18v16H3z M3 9h18 M3 14.5h18 M9 9v11 M15 9v11',
  'tablas-relacionadas': 'M2 3h8v7H2z M14 14h8v7h-8z M2 6h8 M14 17h8 M10 7h7v4 M14 18H7v-5',
  'en-vivo': 'M2 12h5l3-9 4 18 3-9h5',
  proyectado: 'M3 18l7-7 4 4 7-9 M15 6h6v6',
  vendedores: 'M3 10l2-6h14l2 6a3 3 0 0 1-6 0 3 3 0 0 1-6 0 3 3 0 0 1-6 0z M5 13v7h14v-7 M10 20v-5h4v5',
  'edicion-datos': 'M14 5l5 5 M3 21l5-1L21 7l-4-4L4 16z M13 21h8',
  'integracion-datos': 'M3 5h3c5 0 5 7 10 7h5 M3 19h3c5 0 5-7 10-7 M17 8l4 4-4 4',
  'analisis-ofertas': 'M3 3h9l9 9-9 9-9-9z M7 8a1 1 0 1 0 2 0 1 1 0 1 0-2 0',
  reportes: 'M2 4h20 M4 4v12h16V4 M12 16v5 M8 21l4-3 4 3 M8 12v-2 M12 12V7 M16 12V9',
  usuarios: 'M5 8a4 4 0 1 0 8 0 4 4 0 1 0-8 0 M2 20a7 6 0 0 1 14 0 M16 4a4 4 0 0 1 0 8 M18 15q4 1 4 5',
  configuraciones: 'M3 7h3 M12 7h9 M6 7a3 3 0 1 0 6 0 3 3 0 1 0-6 0 M3 17h9 M18 17h3 M12 17a3 3 0 1 0 6 0 3 3 0 1 0-6 0',
  'arex-ia': 'M10 4Q9 12 2 13q7 1 8 9 1-8 8-9-7-1-8-9z M19 2v6 M16 5h6',
}

function navigationIcon(route) {
  const ns = 'http://www.w3.org/2000/svg'
  const icon = document.createElementNS(ns, 'svg')
  icon.setAttribute('class', 'nav-icon')
  icon.setAttribute('viewBox', '0 0 24 24')
  icon.setAttribute('aria-hidden', 'true')
  const path = document.createElementNS(ns, 'path')
  path.setAttribute('d', navigationIcons[route])
  icon.append(path)
  return icon
}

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
  const showAdvancedAnalysis = getAppearanceDraft().advanced_analysis_visible
  for (const group of navigationGroups) {
    const items = group.items.filter(([path]) => showAdvancedAnalysis || !advancedAnalysisRoutes.has(path))
    if (!items.length) continue
    const groupNode = element('section', 'nav-group')
    groupNode.append(element('h2', 'nav-group-label', group.label))
    for (const [path, label] of items) {
      if (path === 'almacenamiento' && companyContext?.globalRole?.codigo !== 'superadmin_arex') continue
      const link = element('a', `nav-link${route === path ? ' nav-link--active' : ''}`, label)
      link.prepend(navigationIcon(path))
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
  sidebarFooter.append(legalLinks('Documentos del menú principal'))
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
