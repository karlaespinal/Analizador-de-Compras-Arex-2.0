import { ArrowUpRight } from 'lucide-react'
import type { NavigationItem } from '../navigation'

export default function ModulePage({ module }: { module: NavigationItem }) {
  const Icon = module.icon
  const sourceNotFound = module.sourceStatus === 'not-found'

  return (
    <section className="module-page">
      <div className="module-heading">
        <div className="module-icon"><Icon size={22} strokeWidth={1.8} /></div>
        <div>
          <p className="eyebrow">AREX 2.0 · {module.group.toUpperCase()}</p>
          <h1>{module.label}</h1>
          <p className="module-description">{module.description}</p>
        </div>
      </div>
      <div className="module-notice">
        <div className="module-notice-mark"><ArrowUpRight size={19} /></div>
        <div>
          <span className="section-kicker">MIGRACIÓN PROGRESIVA</span>
          <h2>{sourceNotFound ? 'No se localizó una implementación en la versión auditada' : 'Este módulo todavía no está conectado a AREX 2.0'}</h2>
          <p>{sourceNotFound
            ? 'La sección se muestra para registrar el alcance solicitado, pero no se encontró código de ofertas en core/ ni ui/. No se ha creado ni simulado esa funcionalidad.'
            : 'Su funcionalidad continúa disponible en la aplicación Streamlit. Esta pantalla solo presenta la navegación de la nueva plataforma; no ejecuta ni simula el módulo.'}</p>
        </div>
        <span className="status-pill status-pill--pending"><span />{sourceNotFound ? 'No localizado' : 'Pendiente'}</span>
      </div>
    </section>
  )
}