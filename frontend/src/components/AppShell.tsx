import { useEffect, useState } from 'react'
import { LogOut, Menu, Moon, Sun } from 'lucide-react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'

import { getApiHealth } from '../api/client'
import { useAuth } from '../auth/AuthProvider'
import ArexChat from './ArexChat'
import { brandIcon, navigationGroups, navigationItems } from '../navigation'

export type ApiStatus = 'checking' | 'online' | 'offline'

function readInitialTheme(): 'light' | 'dark' {
  try {
    return window.localStorage.getItem('arex-theme') === 'dark' ? 'dark' : 'light'
  } catch {
    return 'light'
  }
}

export default function AppShell() {
  const [apiStatus, setApiStatus] = useState<ApiStatus>('checking')
  const [theme, setTheme] = useState<'light' | 'dark'>(readInitialTheme)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [signOutFailed, setSignOutFailed] = useState(false)
  const { user, signOut } = useAuth()
  const location = useLocation()
  const BrandIcon = brandIcon
  const currentItem = navigationItems.find((item) => {
    const expectedPath = item.path ? `/${item.path}` : '/'
    return location.pathname === expectedPath
  })

  useEffect(() => {
    const controller = new AbortController()
    let retryTimer: number | undefined

    const checkApi = async () => {
      try {
        await getApiHealth(controller.signal)
        if (!controller.signal.aborted) setApiStatus('online')
      } catch {
        if (!controller.signal.aborted) setApiStatus('offline')
      } finally {
        if (!controller.signal.aborted) retryTimer = window.setTimeout(checkApi, 15000)
      }
    }

    void checkApi()

    return () => {
      controller.abort()
      if (retryTimer !== undefined) window.clearTimeout(retryTimer)
    }
  }, [])

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    try {
      window.localStorage.setItem('arex-theme', theme)
    } catch {
      // La preferencia sigue activa durante esta sesión aunque el almacenamiento no esté disponible.
    }
  }, [theme])

  useEffect(() => setMobileMenuOpen(false), [location.pathname])

  async function handleSignOut() {
    setSignOutFailed(false)
    try {
      await signOut()
    } catch {
      setSignOutFailed(true)
    }
  }

  return (
    <div className="app-shell">
      {mobileMenuOpen && (
        <button
          className="sidebar-backdrop"
          aria-label="Cerrar navegación"
          onClick={() => setMobileMenuOpen(false)}
        />
      )}
      <aside className={`sidebar ${mobileMenuOpen ? 'sidebar--open' : ''}`}>
        <div className="brand-lockup">
          <div className="brand-mark"><BrandIcon size={20} strokeWidth={2.2} /></div>
          <div className="brand-copy">
            <span className="brand-name">AREX</span>
            <span className="brand-caption">INTELLIGENCE</span>
          </div>
          <span className="brand-version">2.0</span>
        </div>

        <div className="workspace-chip">
          <span className="workspace-avatar">A</span>
          <span className="workspace-copy">
            <strong>Espacio de trabajo</strong>
            <small>Entorno local</small>
          </span>
          <span className="workspace-caret" aria-hidden="true">⌄</span>
        </div>

        <nav className="primary-nav" aria-label="Navegación principal">
          {navigationGroups.map((group) => (
            <div className="nav-group" key={group}>
              <p className="nav-group-label">{group}</p>
              {navigationItems.filter((item) => item.group === group).map((item) => {
                const Icon = item.icon
                return (
                  <NavLink
                    key={item.path || 'dashboard'}
                    to={item.path ? `/${item.path}` : '/'}
                    end={!item.path}
                    className={({ isActive }) => `nav-link${isActive ? ' nav-link--active' : ''}`}
                  >
                    <Icon size={17} strokeWidth={1.8} />
                    <span>{item.label}</span>
                  </NavLink>
                )
              })}
            </div>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className={`connection-indicator connection-indicator--${apiStatus}`}>
            <span className="connection-dot" />
            <span>{apiStatus === 'checking' ? 'Conectando API' : apiStatus === 'online' ? 'API conectada' : 'API sin conexión'}</span>
          </div>
          <p>Los módulos analíticos se incorporarán progresivamente.</p>
        </div>
      </aside>

      <div className="main-column">
        <header className="topbar">
          <div className="topbar-left">
            <button
              className="icon-button mobile-menu-button"
              aria-label="Abrir navegación"
              onClick={() => setMobileMenuOpen(true)}
            >
              <Menu size={19} />
            </button>
            <div className="breadcrumbs"><span>AREX 2.0</span><span className="breadcrumb-separator">/</span><strong>{currentItem?.label ?? 'Dashboard'}</strong></div>
          </div>
          <div className="topbar-actions">
            <span className="phase-chip"><span />Fase inicial</span>
            <button
              className="icon-button theme-button"
              aria-label={theme === 'light' ? 'Activar modo oscuro' : 'Activar modo claro'}
              title={theme === 'light' ? 'Modo oscuro' : 'Modo claro'}
              onClick={() => setTheme(theme === 'light' ? 'dark' : 'light')}
            >
              {theme === 'light' ? <Moon size={18} /> : <Sun size={18} />}
            </button>
            <div className="account-email" title={user?.email ?? ''}>{user?.email}</div>
            <div className="profile-placeholder" aria-label={`Sesión iniciada: ${user?.email ?? 'usuario'}`}>
              {user?.email?.slice(0, 1).toUpperCase() ?? 'A'}
            </div>
            <button
              className="icon-button sign-out-button"
              type="button"
              aria-label={signOutFailed ? 'No se pudo cerrar sesión; intenta de nuevo' : 'Cerrar sesión'}
              title="Cerrar sesión"
              onClick={() => void handleSignOut()}
            >
              <LogOut size={17} />
            </button>
            {signOutFailed && <span className="account-error" role="alert">No se pudo cerrar sesión</span>}
          </div>
        </header>

        <main className="page-content">
          <Outlet context={{ apiStatus }} />
        </main>
      </div>
      <ArexChat />
    </div>
  )
}