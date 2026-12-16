import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { Activity, AlertCircle, AlertTriangle, Database, FileSpreadsheet, LoaderCircle, RefreshCw, ShieldCheck, TrendingUp, Upload } from 'lucide-react'
import { Link } from 'react-router-dom'

import { useAuth } from '../auth/AuthProvider'
import {
  analyzeLive,
  deleteDataDataset,
  getRelatedCatalog,
  getRelatedTableColumns,
  listRelatedConnections,
  uploadDataPreview,
  type DataPreviewResponse,
  type LiveAnalysisRequest,
  type LiveAnalysisResponse,
  type RelatedCatalog,
  type RelatedColumn,
  type RelatedConnection,
} from '../api/client'
import '../styles/live.css'

type SourceType = 'dataset' | 'sql'
type ResultView = 'trends' | 'low_rotation' | 'peaks' | 'purchase_zone'
type SelectedFields = { date: string; article: string; quantity: string }
type RecordRow = Record<string, unknown>

const EMPTY_FIELDS: SelectedFields = { date: '', article: '', quantity: '' }
const RESULT_VIEWS: Array<{ id: ResultView; label: string }> = [
  { id: 'trends', label: 'Tendencias' },
  { id: 'low_rotation', label: 'Baja rotación' },
  { id: 'peaks', label: 'Picos de venta' },
  { id: 'purchase_zone', label: 'Zona de compra' },
]

function displayValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'number') return value.toLocaleString('es-ES', { maximumFractionDigits: 2 })
  if (typeof value === 'object') return JSON.stringify(value) ?? String(value)
  return String(value)
}

function RecordsTable({ rows }: { rows: RecordRow[] }) {
  const columns = rows.length ? Object.keys(rows[0]) : []
  if (!rows.length) return <div className="live-empty-table">No hay registros para mostrar en esta vista.</div>

  return (
    <div className="live-table-scroll">
      <table className="live-table">
        <thead><tr>{columns.map((column) => <th key={column}>{column.replace(/_/g, ' ')}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={`${String(row.articulo ?? row.date ?? row.fecha ?? 'row')}-${index}`}>
              {columns.map((column) => <td key={column}>{displayValue(row[column])}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function DailyChart({ points }: { points: LiveAnalysisResponse['daily_series'] }) {
  if (!points.length) return <div className="live-empty-table">No hay ventas válidas para graficar.</div>
  const width = 760
  const height = 220
  const padding = 22
  const max = Math.max(...points.map((point) => point.units), 1)
  const coordinates = points.map((point, index) => {
    const x = padding + (index * (width - padding * 2)) / Math.max(points.length - 1, 1)
    const y = height - padding - (point.units / max) * (height - padding * 2)
    return `${x},${y}`
  }).join(' ')

  return (
    <div className="live-chart-wrap">
      <svg className="live-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Unidades vendidas por día">
        <line x1={padding} y1={height - padding} x2={width - padding} y2={height - padding} />
        <line x1={padding} y1={padding} x2={padding} y2={height - padding} />
        <polyline points={coordinates} />
      </svg>
      <div className="live-chart-labels"><span>{points[0].date.slice(0, 10)}</span><span>{points[points.length - 1].date.slice(0, 10)}</span></div>
    </div>
  )
}

export default function LivePage() {
  const { session } = useAuth()
  const accessToken = session?.access_token
  const [sourceType, setSourceType] = useState<SourceType>('dataset')
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<DataPreviewResponse | null>(null)
  const [sheet, setSheet] = useState('')
  const [headerRow, setHeaderRow] = useState(1)
  const [uploadBusy, setUploadBusy] = useState(false)
  const [connections, setConnections] = useState<RelatedConnection[]>([])
  const [connectionId, setConnectionId] = useState('')
  const [schema, setSchema] = useState('')
  const [catalog, setCatalog] = useState<RelatedCatalog | null>(null)
  const [table, setTable] = useState('')
  const [sqlColumns, setSqlColumns] = useState<RelatedColumn[]>([])
  const [connectionError, setConnectionError] = useState('')
  const [fields, setFields] = useState<SelectedFields>(EMPTY_FIELDS)
  const [threshold, setThreshold] = useState(2)
  const [windowDays, setWindowDays] = useState<7 | 14 | 30 | 60 | 90>(30)
  const [coverageDays, setCoverageDays] = useState(30)
  const [analysis, setAnalysis] = useState<LiveAnalysisResponse | null>(null)
  const [analysisRequest, setAnalysisRequest] = useState<LiveAnalysisRequest | null>(null)
  const [activeView, setActiveView] = useState<ResultView>('trends')
  const [busy, setBusy] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [updatedAt, setUpdatedAt] = useState('')
  const requestInFlight = useRef(false)

  useEffect(() => {
    const datasetId = preview?.dataset_id
    if (!datasetId || !accessToken) return
    return () => { void deleteDataDataset(datasetId, accessToken).catch(() => undefined) }
  }, [preview?.dataset_id, accessToken])

  useEffect(() => {
    if (!accessToken) return
    let active = true
    void listRelatedConnections(accessToken)
      .then((items) => { if (active) setConnections(items) })
      .catch((requestError) => { if (active) setConnectionError(requestError instanceof Error ? requestError.message : 'No se pudieron leer las conexiones.') })
    return () => { active = false }
  }, [accessToken])

  useEffect(() => {
    if (!accessToken || sourceType !== 'sql' || !connectionId) {
      setCatalog(null)
      return
    }
    const controller = new AbortController()
    setConnectionError('')
    void getRelatedCatalog(connectionId, accessToken, schema, controller.signal)
      .then((result) => { setCatalog(result) })
      .catch((requestError) => {
        if (!controller.signal.aborted) setConnectionError(requestError instanceof Error ? requestError.message : 'No se pudo consultar el catálogo SQL.')
      })
    return () => controller.abort()
  }, [accessToken, sourceType, connectionId, schema])

  useEffect(() => {
    if (!accessToken || sourceType !== 'sql' || !connectionId || !table) {
      setSqlColumns([])
      return
    }
    let active = true
    void getRelatedTableColumns(connectionId, accessToken, table, schema)
      .then((columns) => { if (active) setSqlColumns(columns) })
      .catch((requestError) => { if (active) setConnectionError(requestError instanceof Error ? requestError.message : 'No se pudieron consultar las columnas.') })
    return () => { active = false }
  }, [accessToken, sourceType, connectionId, schema, table])

  const executeAnalysis = useCallback(async (request: LiveAnalysisRequest, automatic = false) => {
    if (!accessToken || requestInFlight.current) return
    requestInFlight.current = true
    if (automatic) setRefreshing(true)
    else setBusy(true)
    setError('')
    try {
      const result = await analyzeLive(request, accessToken)
      setAnalysis(result)
      setFields(result.fields)
      setUpdatedAt(new Date().toLocaleTimeString('es-ES'))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo analizar la fuente.')
    } finally {
      requestInFlight.current = false
      setBusy(false)
      setRefreshing(false)
    }
  }, [accessToken])

  useEffect(() => {
    if (!analysisRequest || analysisRequest.source_type !== 'sql') return
    const timer = window.setInterval(() => { void executeAnalysis(analysisRequest, true) }, 30_000)
    return () => window.clearInterval(timer)
  }, [analysisRequest, executeAnalysis])

  async function handleUpload() {
    if (!file || !accessToken) {
      setError('Selecciona un archivo CSV o Excel para continuar.')
      return
    }
    setUploadBusy(true)
    setError('')
    setAnalysisRequest(null)
    try {
      const result = await uploadDataPreview(file, accessToken, { sheet, headerRow })
      setPreview(result)
      setSheet(result.selected_sheet ?? '')
      setHeaderRow(result.header_row)
      setFields(EMPTY_FIELDS)
      setAnalysis(null)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo leer el archivo.')
    } finally {
      setUploadBusy(false)
    }
  }

  function changeSource(next: SourceType) {
    setSourceType(next)
    setAnalysis(null)
    setAnalysisRequest(null)
    setFields(EMPTY_FIELDS)
    setError('')
    if (next === 'sql') {
      setPreview(null)
      setFile(null)
    }
  }

  function updateField(key: keyof SelectedFields, value: string) {
    setFields((current) => ({ ...current, [key]: value }))
    setAnalysisRequest(null)
    setAnalysis(null)
  }

  function buildRequest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!accessToken) {
      setError('No se encontró una sesión válida. Vuelve a iniciar sesión.')
      return
    }
    const selectedFieldCount = Object.values(fields).filter(Boolean).length
    if (selectedFieldCount !== 0 && selectedFieldCount !== 3) {
      setError('Asigna las tres columnas de fecha, artículo y cantidad, o deja las tres en detección automática.')
      return
    }
    let request: LiveAnalysisRequest
    if (sourceType === 'dataset') {
      if (!preview?.dataset_id || sheet !== (preview.selected_sheet ?? '') || headerRow !== preview.header_row) {
        setError('Procesa el archivo con la hoja y fila de encabezado seleccionadas antes del análisis.')
        return
      }
      request = {
        source_type: 'dataset',
        dataset_id: preview.dataset_id,
        umbral_pico: threshold,
        ventana_dias: windowDays,
        dias_cobertura: coverageDays,
      }
    } else {
      if (!connectionId || !table) {
        setError('Selecciona una conexión y una tabla o vista de ventas.')
        return
      }
      request = {
        source_type: 'sql',
        connection_id: connectionId,
        schema: schema || null,
        table,
        umbral_pico: threshold,
        ventana_dias: windowDays,
        dias_cobertura: coverageDays,
      }
    }
    if (fields.date && fields.article && fields.quantity) {
      request.date_column = fields.date
      request.article_column = fields.article
      request.quantity_column = fields.quantity
    }
    setAnalysisRequest(request)
    void executeAnalysis(request)
  }

  const datasetReady = Boolean(preview?.dataset_id)
    && sheet === (preview?.selected_sheet ?? '')
    && headerRow === preview?.header_row
  const availableColumns = sourceType === 'dataset'
    ? (datasetReady ? preview?.columns ?? [] : [])
    : sqlColumns.map((column) => column.Columna)
  const activeRows = analysis ? analysis[activeView] as RecordRow[] : []

  return (
    <section className="live-page">
      <header className="live-heading">
        <div>
          <p className="eyebrow">AREX 2.0 · MONITOREO COMERCIAL</p>
          <h1>En vivo</h1>
          <p>Analiza ventas, cambios de tendencia y señales de abastecimiento con tus propios datos.</p>
        </div>
        <span className={`live-status${analysis ? ' live-status--active' : ''}`}><Activity size={15} />{analysis ? 'Monitor activo' : 'Esperando fuente'}</span>
      </header>

      <form className="live-source-card" onSubmit={buildRequest}>
        <div className="live-card-heading">
          <div><span className="live-kicker">FUENTE DE VENTAS</span><h2>¿Qué datos quieres analizar?</h2></div>
          <ShieldCheck size={19} aria-hidden="true" />
        </div>
        <div className="live-source-toggle" role="group" aria-label="Tipo de fuente">
          <button type="button" className={sourceType === 'dataset' ? 'is-selected' : ''} onClick={() => changeSource('dataset')}><FileSpreadsheet size={16} />Archivo Excel / CSV</button>
          <button type="button" className={sourceType === 'sql' ? 'is-selected' : ''} onClick={() => changeSource('sql')}><Database size={16} />Conexión SQL</button>
        </div>

        {sourceType === 'dataset' ? (
          <div className="live-source-fields">
            <label className="live-file-picker">
              <Upload size={19} />
              <span><strong>{file?.name ?? 'Seleccionar archivo'}</strong><small>CSV, XLSX o XLSM · hasta 20 MB</small></span>
              <input
                type="file"
                accept=".csv,.xlsx,.xlsm"
                onChange={(event) => {
                  setFile(event.target.files?.[0] ?? null)
                  setPreview(null)
                  setAnalysis(null)
                  setAnalysisRequest(null)
                  setError('')
                }}
              />
            </label>
            {preview?.sheets.length ? (
              <label className="live-control">Hoja de cálculo
                <select value={sheet} onChange={(event) => {
                  setSheet(event.target.value)
                  setAnalysis(null)
                  setAnalysisRequest(null)
                }}>
                  {preview.sheets.map((item) => <option key={item} value={item}>{item}</option>)}
                </select>
              </label>
            ) : null}
            <label className="live-control live-header-row">Fila de encabezado
              <input type="number" min={1} max={50} value={headerRow} onChange={(event) => {
                setHeaderRow(Number(event.target.value))
                setAnalysis(null)
                setAnalysisRequest(null)
              }} />
            </label>
            <button type="button" className="live-button live-button--secondary" disabled={!file || uploadBusy} onClick={() => void handleUpload()}>
              {uploadBusy ? <LoaderCircle className="live-spin" size={16} /> : <Upload size={16} />}
              {preview ? 'Procesar selección' : 'Procesar archivo'}
            </button>
            {preview ? <p className="live-source-note">{preview.filename} · {preview.rows.toLocaleString('es-ES')} filas · carga temporal.</p> : null}
          </div>
        ) : (
          <div className="live-source-fields live-sql-fields">
            {connections.length ? (
              <>
                <label className="live-control">Conexión activa
                  <select value={connectionId} onChange={(event) => {
                    setConnectionId(event.target.value)
                    setSchema('')
                    setTable('')
                    setFields(EMPTY_FIELDS)
                    setAnalysis(null)
                    setAnalysisRequest(null)
                  }}>
                    <option value="">Selecciona conexión</option>
                    {connections.map((connection) => <option key={connection.connection_id} value={connection.connection_id}>{connection.label}</option>)}
                  </select>
                </label>
                {catalog?.schemas.length ? (
                  <label className="live-control">Esquema
                    <select value={schema} onChange={(event) => {
                      setSchema(event.target.value)
                      setTable('')
                      setFields(EMPTY_FIELDS)
                      setAnalysis(null)
                      setAnalysisRequest(null)
                    }}>
                      <option value="">Esquema predeterminado</option>
                      {catalog.schemas.map((item) => <option key={item} value={item}>{item}</option>)}
                    </select>
                  </label>
                ) : null}
                <label className="live-control">Tabla o vista
                  <select value={table} onChange={(event) => {
                    setTable(event.target.value)
                    setFields(EMPTY_FIELDS)
                    setAnalysis(null)
                    setAnalysisRequest(null)
                  }}>
                    <option value="">Selecciona tabla</option>
                    {(catalog?.tables ?? []).map((item) => <option key={item.name} value={item.name}>{item.name}{item.kind === 'view' ? ' · vista' : ''}</option>)}
                  </select>
                </label>
                {!catalog && !connectionError ? <span className="live-source-note">Consultando tablas disponibles…</span> : null}
              </>
            ) : (
              <div className="live-connection-empty">
                <Database size={18} />
                <span>Abre primero una conexión SQL en <Link to="/tablas-relacionadas">Tablas relacionadas</Link>.</span>
              </div>
            )}
            {connectionError ? <p className="live-inline-error">{connectionError}</p> : null}
            {table ? <p className="live-source-note">Solo lectura · se consultan como máximo 5.000 filas recientes por actualización.</p> : null}
          </div>
        )}

        {availableColumns.length ? (
          <div className="live-mapping">
            <div className="live-card-heading"><div><span className="live-kicker">ASIGNACIÓN DE CAMPOS</span><h2>Revisa qué columnas representan cada dato</h2></div></div>
            <div className="live-mapping-grid">
              {([
                ['date', 'Fecha de venta'],
                ['article', 'Código o artículo'],
                ['quantity', 'Cantidad vendida'],
              ] as const).map(([key, label]) => (
                <label className="live-control" key={key}>{label}
                  <select value={fields[key]} onChange={(event) => updateField(key, event.target.value)}>
                    <option value="">Detectar automáticamente</option>
                    {availableColumns.map((column) => <option key={column} value={column}>{column}</option>)}
                  </select>
                </label>
              ))}
            </div>
          </div>
        ) : null}

        <div className="live-settings">
          <label className="live-control">Sensibilidad de picos
            <select value={threshold} onChange={(event) => { setThreshold(Number(event.target.value)); setAnalysisRequest(null); setAnalysis(null) }}>
              {[1, 1.5, 2, 2.5, 3, 3.5, 4].map((value) => <option key={value} value={value}>{value.toFixed(1)} desviaciones</option>)}
            </select>
          </label>
          <label className="live-control">Periodo de comparación
            <select value={windowDays} onChange={(event) => { setWindowDays(Number(event.target.value) as typeof windowDays); setAnalysisRequest(null); setAnalysis(null) }}>
              {[7, 14, 30, 60, 90].map((value) => <option key={value} value={value}>{value} días</option>)}
            </select>
          </label>
          <label className="live-control">Cobertura objetivo
            <select value={coverageDays} onChange={(event) => { setCoverageDays(Number(event.target.value)); setAnalysisRequest(null); setAnalysis(null) }}>
              {[7, 14, 30, 60, 90, 120].map((value) => <option key={value} value={value}>{value} días</option>)}
            </select>
          </label>
          <button className="live-button" type="submit" disabled={busy || uploadBusy || (sourceType === 'dataset' && !datasetReady)}>
            {busy ? <LoaderCircle className="live-spin" size={16} /> : <TrendingUp size={16} />}
            {busy ? 'Analizando…' : 'Analizar ventas'}
          </button>
        </div>
      </form>

      {error ? <div className="live-error" role="alert"><AlertCircle size={17} />{error}</div> : null}

      {analysis ? (
        <div className="live-results">
          <div className="live-results-heading">
            <div><span className="live-kicker">RESULTADOS REALES</span><h2>Resumen comercial</h2><p>{analysis.source} · {analysis.source_rows.toLocaleString('es-ES')} filas leídas · actualizado {updatedAt || 'ahora'}</p></div>
            <button type="button" className="live-button live-button--secondary" disabled={refreshing || busy} onClick={() => analysisRequest && void executeAnalysis(analysisRequest, true)}>
              {refreshing ? <LoaderCircle className="live-spin" size={16} /> : <RefreshCw size={16} />}Actualizar
            </button>
          </div>
          {analysis.more_rows_available ? <p className="live-limit-note">La consulta SQL contiene más registros; el análisis usa las {analysis.limits.sql_rows.toLocaleString('es-ES')} filas más recientes.</p> : null}

          <div className="live-kpi-grid">
            <article className="live-kpi"><span>Unidades vendidas</span><strong>{displayValue(analysis.summary.unidades)}</strong><small>Última venta: {analysis.summary.ultima_venta}</small></article>
            <article className="live-kpi"><span>Artículos</span><strong>{analysis.summary.articulos.toLocaleString('es-ES')}</strong><small>Con ventas registradas</small></article>
            <article className="live-kpi live-kpi--warning"><span>Picos detectados</span><strong>{analysis.summary.picos.toLocaleString('es-ES')}</strong><small>Señales estadísticas</small></article>
            <article className="live-kpi"><span>Baja rotación</span><strong>{analysis.summary.baja_rotacion.toLocaleString('es-ES')}</strong><small>Actividad reducida</small></article>
          </div>

          {analysis.summary.picos > 0 ? (
            <div className="live-alert"><AlertTriangle size={18} /><div><strong>Se detectaron picos de venta</strong><span>Valida estas señales comercialmente; no son recomendaciones automáticas de compra.</span></div></div>
          ) : null}

          <section className="live-panel">
            <div className="live-panel-heading"><div><span className="live-kicker">ACTIVIDAD</span><h2>Unidades por día</h2></div><span>Hasta {analysis.limits.chart_days} días visibles</span></div>
            <DailyChart points={analysis.daily_series} />
          </section>

          <section className="live-panel live-table-panel">
            <nav className="live-view-tabs" aria-label="Resultados del análisis">
              {RESULT_VIEWS.map((view) => <button key={view.id} type="button" className={activeView === view.id ? 'is-active' : ''} onClick={() => setActiveView(view.id)}>{view.label}</button>)}
            </nav>
            {activeView === 'peaks' && analysis.peaks.length === 0
              ? <div className="live-no-peaks">No se detectaron picos con la sensibilidad seleccionada.</div>
              : <RecordsTable rows={activeRows} />}
            <p className="live-table-note">Se muestran hasta {analysis.limits.result_rows} filas por vista.</p>
          </section>

          <p className="live-footnote"><ShieldCheck size={15} />Zona de compra muestra demanda objetivo; el inventario no está vinculado a esta carga web y por eso no se calcula un sugerido de compra.</p>
          {analysis.source_type === 'sql' ? <p className="live-poll-note"><span className="live-pulse-dot" />Actualización automática cada 30 segundos mientras esta página permanezca abierta{refreshing ? ' · consultando…' : ''}.</p> : null}
        </div>
      ) : (
        <div className="live-waiting"><div><Activity size={23} /></div><h2>{preview && !datasetReady ? 'Procesa los cambios del archivo' : datasetReady || (sourceType === 'sql' && Boolean(connectionId && table)) ? 'Fuente lista para analizar' : 'Esperando una fuente de ventas'}</h2><p>Carga un archivo o elige una tabla SQL; AREX solo mostrará resultados derivados de los datos seleccionados.</p></div>
      )}
    </section>
  )
}