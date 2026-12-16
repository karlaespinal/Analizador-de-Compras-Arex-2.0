import {
  Activity,
  BarChart3,
  Boxes,
  BrainCircuit,
  ChartNoAxesCombined,
  Database,
  FileBarChart,
  GitMerge,
  LayoutDashboard,
  Network,
  Pencil,
  Settings2,
  ShoppingBasket,
  UsersRound,
  type LucideIcon,
} from 'lucide-react'

export interface NavigationItem {
  label: string
  path: string
  group: string
  description: string
  icon: LucideIcon
  sourceStatus?: 'legacy' | 'not-found'
}

export const navigationItems: NavigationItem[] = [
  {
    label: 'Dashboard',
    path: '',
    group: 'Principal',
    description: 'Resumen ejecutivo de compras e inventario.',
    icon: LayoutDashboard,
  },
  {
    label: 'Datos lineal',
    path: 'datos-lineal',
    group: 'Principal',
    description: 'Fuentes, importación y exploración de datos.',
    icon: Database,
  },
  {
    label: 'Tablas relacionadas',
    path: 'tablas-relacionadas',
    group: 'Principal',
    description: 'Relaciones entre las tablas conectadas.',
    icon: Network,
  },
  {
    label: 'En vivo',
    path: 'en-vivo',
    group: 'Principal',
    description: 'Seguimiento de señales comerciales.',
    icon: Activity,
  },
  {
    label: 'Proyectado',
    path: 'proyectado',
    group: 'Principal',
    description: 'Planificación y sugerencias de compra.',
    icon: ChartNoAxesCombined,
  },
  {
    label: 'Vendedores',
    path: 'vendedores',
    group: 'Operación',
    description: 'Análisis de vendedores y proveedores.',
    icon: ShoppingBasket,
  },
  {
    label: 'Edición de datos',
    path: 'edicion-datos',
    group: 'Operación',
    description: 'Herramientas para preparar datos.',
    icon: Pencil,
  },
  {
    label: 'Integración de datos',
    path: 'integracion-datos',
    group: 'Operación',
    description: 'Combinación y diagnóstico de fuentes.',
    icon: GitMerge,
  },
  {
    label: 'Análisis de ofertas',
    path: 'analisis-ofertas',
    group: 'Operación',
    description: 'Módulo solicitado; no localizado en la versión auditada.',
    icon: BarChart3,
    sourceStatus: 'not-found',
  },
  {
    label: 'Presentaciones y reportes',
    path: 'reportes',
    group: 'Operación',
    description: 'Informes y presentaciones ejecutivas.',
    icon: FileBarChart,
  },
  {
    label: 'Usuarios y empresas',
    path: 'usuarios',
    group: 'Administración',
    description: 'Acceso, membresías y contexto empresarial.',
    icon: UsersRound,
  },
  {
    label: 'Configuraciones',
    path: 'configuraciones',
    group: 'Administración',
    description: 'Preferencias y conexiones de AREX.',
    icon: Settings2,
  },
  {
    label: 'AREX IA',
    path: 'arex-ia',
    group: 'Inteligencia',
    description: 'Asistente analítico de AREX.',
    icon: BrainCircuit,
  },
]

export const navigationGroups = ['Principal', 'Operación', 'Administración', 'Inteligencia']

export const brandIcon = Boxes