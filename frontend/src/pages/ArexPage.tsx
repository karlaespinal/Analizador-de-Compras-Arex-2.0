import { ArrowUpRight, Bot, MessageCircle, ShieldAlert, Volume2 } from 'lucide-react'

export default function ArexPage() {
  return (
    <section className="arex-page">
      <div className="arex-page-heading">
        <span className="arex-page-icon"><Bot size={23} /></span>
        <div>
          <p className="eyebrow">AREX 2.0 · INTELIGENCIA</p>
          <h1>AREX IA</h1>
          <p>Asistente conversacional para compras, abastecimiento e inventarios.</p>
        </div>
      </div>

      <div className="arex-page-card">
        <div className="arex-page-card-icon"><MessageCircle size={20} /></div>
        <div>
          <span className="section-kicker">ASISTENTE CON IA</span>
          <h2>Abre Arex desde cualquier módulo</h2>
          <p>El chat conserva la conversación mientras navegas por AREX 2.0 y muestra la respuesta progresivamente. Configura la clave Gemini en el backend para recibir respuestas.</p>
          <button type="button" className="arex-page-open" onClick={() => window.dispatchEvent(new Event('arex:open-chat'))}>
            Abrir chat <ArrowUpRight size={15} />
          </button>
        </div>
      </div>

      <div className="arex-page-limits">
        <div><ShieldAlert size={17} /><strong>Alcance de esta entrega</strong></div>
        <p>El chat aún no recibe archivos, métricas, contexto de empresa ni conexiones del sistema. No puede ejecutar herramientas ni modificar datos; las respuestas sobre fuentes propias deben validarse cuando esa integración esté disponible.</p>
      </div>
      <div className="arex-page-capabilities"><span><MessageCircle size={14} /> Historial durante la navegación</span><span><Volume2 size={14} /> Lectura con voz del navegador</span></div>
    </section>
  )
}