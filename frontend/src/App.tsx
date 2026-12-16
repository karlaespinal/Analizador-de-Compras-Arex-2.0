import { lazy, Suspense } from 'react'
import { Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom'

import AppShell from './components/AppShell'
import { AuthProvider, useAuth } from './auth/AuthProvider'
import { navigationItems } from './navigation'

const DashboardPage = lazy(() => import('./pages/DashboardPage'))
const ModulePage = lazy(() => import('./pages/ModulePage'))
const DataLinealPage = lazy(() => import('./pages/DataLinealPage'))
const DataEditorPage = lazy(() => import('./pages/DataEditorPage'))
const RelatedTablesPage = lazy(() => import('./pages/RelatedTablesPage'))
const LivePage = lazy(() => import('./pages/LivePage'))
const ProjectedPage = lazy(() => import('./pages/ProjectedPage'))
const SellersPage = lazy(() => import('./pages/SellersPage'))
const ReportsPage = lazy(() => import('./pages/ReportsPage'))
const IntegrationPage = lazy(() => import('./pages/IntegrationPage'))
const ArexPage = lazy(() => import('./pages/ArexPage'))
const AuthPage = lazy(() => import('./pages/AuthPage'))

function AuthLoading() {
  return <div className="app-loading" role="status">Comprobando sesión…</div>
}

function ProtectedRoutes() {
  const { loading, user } = useAuth()
  const location = useLocation()

  if (loading) return <AuthLoading />
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  return <Outlet />
}

function LoginRoute() {
  const { loading, user, isPasswordRecovery } = useAuth()
  const location = useLocation()
  const returnTo = (location.state as { from?: string } | null)?.from

  if (loading) return <AuthLoading />
  if (user && !isPasswordRecovery) return <Navigate to={returnTo || '/'} replace />
  return <AuthPage />
}

export default function App() {
  return (
    <AuthProvider>
      <Suspense fallback={<div className="app-loading" role="status">Cargando AREX…</div>}>
        <Routes>
          <Route path="/login" element={<LoginRoute />} />
          <Route element={<ProtectedRoutes />}>
            <Route element={<AppShell />}>
              <Route index element={<DashboardPage />} />
              {navigationItems
                .filter((item) => item.path)
                .map((item) => (
                  <Route
                    key={item.path}
                    path={item.path}
                    element={
                      item.path === 'datos-lineal' ? <DataLinealPage />
                        : item.path === 'edicion-datos' ? <DataEditorPage />
                          : item.path === 'tablas-relacionadas' ? <RelatedTablesPage />
                            : item.path === 'en-vivo' ? <LivePage />
                              : item.path === 'proyectado' ? <ProjectedPage />
                                : item.path === 'vendedores' ? <SellersPage />
                                  : item.path === 'reportes' ? <ReportsPage />
                                    : item.path === 'integracion-datos' ? <IntegrationPage />
                                      : item.path === 'arex-ia' ? <ArexPage />
                                        : <ModulePage module={item} />
                    }
                  />
                ))}
              <Route path="*" element={<Navigate to="/" replace />} />
            </Route>
          </Route>
        </Routes>
      </Suspense>
    </AuthProvider>
  )
}