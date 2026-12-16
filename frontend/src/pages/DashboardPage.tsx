import { useState, type FormEvent } from 'react'
import { useOutletContext } from 'react-router-dom'
import { AlertCircle, ArrowDownRight, ArrowUpRight, Boxes, Database, FileSpreadsheet, LoaderCircle, Sparkles, Upload } from 'lucide-react'

import { useAuth } from '../auth/AuthProvider'
import { uploadDashboardSummary, type DashboardSummaryResponse } from '../api/client'
import type { ApiStatus } from '../components/AppShell'

const metricLabels: Record<string, string> = {
  skus: 'Artículos analizados',
  valor_inventario: 'Valor estimado del inventario',
  rotura: 'En rotura',
  bajo_minimo: 'Bajo mínimo',
  sobrestock: 'Sobrestock',
  sugerido_unidades: 'Unidades sugeridas',
  sugerido_valor: 'Valor sugerido de compra',
  lead_prom: 'Lead time promedio (días)',
}

const metricOrder = Object.keys(metricLabels)

function formatMetric(value: number): string {
  return new Intl.NumberFormat('es-ES', { maximumFractionDigits: 2 }).format(value)
}

export default function DashboardPage() {
  const { apiStatus } = useOutletContext<{ apiStatus: ApiStatus }>()
  const { session } = useAuth()
  const [file, setFile] = useState<File | null>(null)
  const [sheet, setSheet] = useState('')
  const [headerRow, setHeaderRow] = useState(1)
  const [result, setResult] = useState<DashboardSummaryResponse | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    if (!file) {
      setError('Selecciona un archivo CSV o Excel para calcular el resumen.')
      return
    }
    if (!session?.access_token) {
      setError('No se encontró una sesión válida. Vuelve a iniciar sesión.')
      return
    }

    setBusy(true)
    try {
      const summary = await uploadDashboardSummary(file, session.access_token, { sheet, headerRow })
      setResult(summary)
      setSheet(summary.selected_sheet ?? '')
      setHeaderRow(summary.header_row)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo calcular el Dashboard.')
    } finally {
      setBusy(false)
    }
  }

  const metrics = result
    ? metricOrder.filter((key) => key in result.summary).map((key) => ({
      key,
      label: metricLabels[key],
      value: formatMetric(result.summary[key]),
    }))
    : []
  const maxStockCount = result ? Math.max(1, ...Object.values(result.stock_distribution)) : 1

  return (
    <div className="dashboard-page">
      <section className="welcome-row">
        <div>
          <p className="eyebrow"><Sparkles size={14} /> PLATAFORMA DE INTELIGENCIA DE COMPRAS</p>
          <h1>Decisiones de compra,<br /><span>con mejor contexto.</span></h1>
          <p className="welcome-description">
            AREX reúne análisis de inventario, abastecimiento y datos empresariales en un solo espacio.
          </p>
        </div>
        <div className="welcome-orbit" aria-hidden="true">
          <div className="orbit orbit--outer" />
          <div className="orbit orbit--inner" />
          <div className="orbit-center"><Boxes size={30} strokeWidth={1.6} /></div>
          <span className="orbit-node orbit-node--one"><Database size={15} /></span>
          <span className="orbit-node orbit-node--two"><ArrowUpRight size={15} /></span>
          <span className="orbit-node orbit-node--three"><ArrowDownRight size={15} /></span>
        </div>
      </section>

      <section className="connection-card" aria-live="polite">
        <div className={`connection-card-icon connection-card-icon--${apiStatus}`}>
          <Database size={20} />
        </div>
        <div className="connection-card-copy">
          <span className="section-kicker">ESTADO DE LA NUEVA PLATAFORMA</span>
          <h2>{apiStatus === 'online' ? 'Conexión con el backend establecida' : apiStatus === 'checking' ? 'Comprobando conexión con el backend' : 'El backend todavía no está disponible'}</h2>
          <p>
            {apiStatus === 'online'
              ? 'La API está disponible para calcular el resumen; los demás módulos analíticos siguen pendientes.'
              : apiStatus === 'checking'
                ? 'Verificando el endpoint de salud de AREX 2.0.'
                : 'Inicia FastAPI para habilitar la comunicación inicial. La aplicación Streamlit sigue funcionando por separado.'}
          </p>
        </div>
        <span className={`status-pill status-pill--${apiStatus}`}>
          <span />{apiStatus === 'online' ? 'En línea' : apiStatus === 'checking' ? 'Verificando' : 'Desconectado'}
        </span>
      </section>

      <form className="dashboard-source-card" onSubmit={(event) => void handleSubmit(event)}>
        <div className="dashboard-source-heading">
          <div className="dashboard-source-icon"><FileSpreadsheet size={19} /></div>
          <div>
            <span className="section-kicker">RESUMEN ANALÍTICO</span>
            <h2>Analizar una fuente de inventario</h2>
            <p>AREX calcula los indicadores disponibles en el archivo usando sus reglas de inventario existentes.</p>
          </div>
        </div>
        <div className="dashboard-source-controls">
          <label className="dashboard-file-picker">
            <span>Archivo CSV o Excel</span>
            <input
              accept=".csv,.xlsx,.xlsm"
              type="file"
              onChange={(event) => {
                setFile(event.target.files?.[0] ?? null)
                setSheet('')
                setResult(null)
                setError('')
              }}
            />
          </label>
          {result?.sheets.length ? (
            <label className="dashboard-field">
              <span>Hoja</span>
              <select value={sheet} onChange={(event) => setSheet(event.target.value)}>
                {result.sheets.map((item) => <option key={item} value={item}>{item}</option>)}
              </select>
            </label>
          ) : null}
          <label className="dashboard-field dashboard-header-field">
            <span>Fila de encabezado</span>
            <input
              max={50}
              min={1}
              type="number"
              value={headerRow}
              onChange={(event) => setHeaderRow(Math.min(50, Math.max(1, Number(event.target.value) || 1)))}
            />
          </label>
          <button className="dashboard-analyze-button" disabled={!file || busy} type="submit">
            {busy ? <LoaderCircle className="dashboard-spinner" size={16} /> : <Upload size={16} />}
            {busy ? 'Calculando…' : result ? 'Actualizar resumen' : 'Calcular resumen'}
          </button>
        </div>
        {error && <div className="dashboard-error" role="alert"><AlertCircle size={16} />{error}</div>}
        <p className="dashboard-privacy-note">La API valida tu sesión, calcula los agregados en Python y no conserva ni devuelve el archivo completo.</p>
      </form>

      {result ? (
        <section className="dashboard-results" aria-live="polite">
          <div className="dashboard-results-heading">
            <div>
              <span className="section-kicker">RESULTADOS DE LA FUENTE</span>
              <h2>{result.filename}</h2>
              <p>{result.rows.toLocaleString('es')} filas · {result.columns.length.toLocaleString('es')} columnas · encabezado en fila {result.header_row}</p>
            </div>
          </div>
          <div className="dashboard-metric-grid">
            {metrics.map((metric) => (
              <article className="dashboard-metric-card" key={metric.key}>
                <span>{metric.label}</span>
                <strong>{metric.value}</strong>
              </article>
            ))}
          </div>
          {Object.keys(result.stock_distribution).length ? (
            <section className="dashboard-stock-card">
              <div className="dashboard-stock-heading">
                <div>
                  <span className="section-kicker">DISPONIBILIDAD</span>
                  <h3>Estado del inventario</h3>
                </div>
                <span>{result.rows.toLocaleString('es')} artículos</span>
              </div>
              <div className="dashboard-stock-list">
                {Object.entries(result.stock_distribution).map(([state, count]) => (
                  <div className="dashboard-stock-row" key={state}>
                    <span>{state}</span>
                    <div className="dashboard-stock-track" aria-hidden="true">
                      <span style={{ width: `${(count / maxStockCount) * 100}%` }} />
                    </div>
                    <strong>{count.toLocaleString('es')}</strong>
                  </div>
                ))}
              </div>
            </section>
          ) : (
            <p className="dashboard-mapping-notice">No se encontró una columna de stock; se muestra únicamente el conteo real de filas.</p>
          )}
          <div className="dashboard-mapping-note">
            <Database size={15} />
            <span>
              Columnas detectadas: {Object.entries(result.mapping).filter(([, column]) => column).map(([role, column]) => `${role}: ${column}`).join(' · ') || 'ninguna'}.
              {' '}El archivo se procesa temporalmente; los valores monetarios no incluyen moneda configurada.
            </span>
          </div>
        </section>
      ) : (
        <section className="dashboard-empty-card">
          <div className="dashboard-empty-mark"><Database size={21} /></div>
          <h2>Sin fuente analizada</h2>
          <p>Selecciona un archivo compatible para ver métricas calculadas sobre sus datos reales. No se mostrarán cifras de ejemplo.</p>
        </section>
      )}
    </div>
  )
}