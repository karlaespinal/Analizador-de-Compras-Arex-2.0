import { useEffect, useState, type FormEvent } from 'react'
import { AlertCircle, BarChart3, Database, FileSpreadsheet, LoaderCircle, ShieldCheck, ShoppingBasket, Upload } from 'lucide-react'
import { Link } from 'react-router-dom'

import {
  analyzeSellers,
  deleteDataDataset,
  getRelatedCatalog,
  getRelatedTableColumns,
  listRelatedConnections,
  suggestSellersMapping,
  uploadDataPreview,
  type DataPreviewResponse,
  type RelatedCatalog,
  type RelatedColumn,
  type RelatedConnection,
  type SellersAnalysisResponse,
  type SellersBlock,
  type SellersField,
} from '../api/client'
import { useAuth } from '../auth/AuthProvider'
import '../styles/sellers.css'

type SourceType = 'dataset' | 'sql'
type MonthlyPoint = NonNullable<SellersAnalysisResponse['commercial']>['monthly'][number]

interface BlockState {
  sourceType: SourceType
  file: File | null
  preview: DataPreviewResponse | null
  sheet: string
  headerRow: number
  fields: SellersField[]
  mapping: Record<string, string | null>
  mappingSourceKey: string
  connectionId: string
  schema: string
  table: string
  sqlColumns: RelatedColumn[]
  historicalUnitsM12: string
  historicalUnitsM1: string
  historicalSalesM12: string
  historicalSalesM1: string
  analysis: SellersAnalysisResponse | null
}

function emptyBlock(): BlockState {
  return {
    sourceType: 'dataset',
    file: null,
    preview: null,
    sheet: '',
    headerRow: 1,
    fields: [],
    mapping: {},
    mappingSourceKey: '',
    connectionId: '',
    schema: '',
    table: '',
    sqlColumns: [],
    historicalUnitsM12: '',
    historicalUnitsM1: '',
    historicalSalesM12: '',
    historicalSalesM1: '',
    analysis: null,
  }
}

function displayNumber(value: number | null | undefined, fractionDigits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return 'No disponible'
  return value.toLocaleString('es-ES', { maximumFractionDigits: fractionDigits })
}

function displayValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'number') return value.toLocaleString('es-ES', { maximumFractionDigits: 2 })
  if (typeof value === 'object') return JSON.stringify(value) ?? String(value)
  return String(value)
}

function RankingTable({ rows }: { rows: Array<Record<string, unknown>> }) {
  if (!rows.length) return <div className="sellers-empty-table">No hay datos de ranking disponibles con el mapeo actual.</div>
  const columns = Object.keys(rows[0])
  return (
    <div className="sellers-table-scroll">
      <table className="sellers-table">
        <thead><tr>{columns.map((column) => <th key={column}>{column}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={`${String(row.Vendedor ?? row.Proveedor ?? index)}-${index}`}>
              {columns.map((column) => <td key={column}>{displayValue(row[column])}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function MonthlyChart({ title, points, field, coverage }: {
  title: string
  points: MonthlyPoint[]
  field: 'units' | 'net_sales'
  coverage: number
}) {
  const values = points.map((point) => point[field]).filter((value): value is number => value !== null)
  if (!values.length) {
    return <article className="sellers-panel"><div className="sellers-panel-heading"><h2>{title}</h2></div><div className="sellers-empty-table">No hay una serie disponible. Asigna las columnas mensuales o fecha y valores transaccionales.</div></article>
  }

  const min = Math.min(0, ...values)
  const max = Math.max(0, ...values)
  const range = max - min || 1
  const width = 720
  const height = 190
  const chartTop = 15
  const chartBottom = 148
  const chartHeight = chartBottom - chartTop
  const zeroY = chartTop + (max / range) * chartHeight
  const slot = width / Math.max(points.length, 1)
  const barWidth = Math.min(30, slot * 0.52)

  return (
    <article className="sellers-panel">
      <div className="sellers-panel-heading"><h2>{title}</h2><span>Cobertura {coverage}/12 meses</span></div>
      <div className="sellers-chart-wrap">
        <svg className="sellers-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${title}, últimos doce meses`}>
          <line x1="0" y1={zeroY} x2={width} y2={zeroY} />
          {points.map((point, index) => {
            const value = point[field]
            if (value === null) return null
            const barHeight = Math.max((Math.abs(value) / range) * chartHeight, 1)
            const x = index * slot + (slot - barWidth) / 2
            const y = value >= 0 ? zeroY - barHeight : zeroY
            return <rect key={point.month} x={x} y={y} width={barWidth} height={barHeight} rx="3"><title>{`${point.month}: ${displayNumber(value)}`}</title></rect>
          })}
          {points.map((point, index) => (
            <text key={`${point.month}-label`} x={index * slot + slot / 2} y="177" textAnchor="middle">{point.month}</text>
          ))}
        </svg>
      </div>
      <p className="sellers-chart-note">Los meses sin información permanecen vacíos; no se interpretan como cero.</p>
    </article>
  )
}

function Metric({ label, value, note }: { label: string; value: string; note?: string }) {
  return <article className="sellers-kpi"><span>{label}</span><strong>{value}</strong>{note && <small>{note}</small>}</article>
}

function SupplierBars({ rows }: { rows: Array<Record<string, unknown>> }) {
  const topRows = rows.slice(0, 10)
  const maximum = Math.max(1, ...topRows.map((row) => Math.abs(Number(row.Compras) || 0)))
  if (!topRows.length) return null
  return (
    <article className="sellers-panel">
      <div className="sellers-panel-heading"><h2>Comparativo de compras</h2><span>Primeros 10 proveedores del ranking</span></div>
      <div className="sellers-supplier-bars">
        {topRows.map((row, index) => {
          const value = Number(row.Compras) || 0
          return <div className="sellers-supplier-bar" key={`${String(row.Proveedor ?? index)}-${index}`}><span>{String(row.Proveedor ?? 'Sin nombre')}</span><div><i style={{ width: `${Math.abs(value) / maximum * 100}%` }} /></div><strong>{displayNumber(value)}</strong></div>
        })}
      </div>
    </article>
  )
}

function SellersResults({ analysis }: { analysis: SellersAnalysisResponse }) {
  if (analysis.block === 'comercial' && analysis.commercial) {
    const { metrics, monthly, ranking } = analysis.commercial
    return (
      <section className="sellers-results">
        <header className="sellers-results-heading">
          <div><p className="sellers-kicker">ANÁLISIS COMERCIAL</p><h2>Indicadores de vendedores</h2><p>{analysis.source} · {analysis.rows.toLocaleString('es-ES')} filas analizadas</p></div>
          <span className="sellers-status sellers-status--active"><ShieldCheck size={14} /> Cálculo completado</span>
        </header>
        {analysis.more_rows_available && <p className="sellers-limit-note">La consulta SQL llegó al límite de filas. Los indicadores reflejan únicamente las filas leídas.</p>}
        {analysis.warnings.map((warning) => <p className="sellers-warning" key={warning}><AlertCircle size={15} />{warning}</p>)}
        <div className="sellers-kpi-grid">
          <Metric label="Unidades vendidas · 12 meses" value={displayNumber(metrics.units_total, 0)} note={`Cobertura: ${metrics.units_coverage}/12 meses`} />
          <Metric label="Promedio mensual de unidades" value={displayNumber(metrics.units_average, 1)} />
          <Metric label="Ventas netas · 12 meses" value={displayNumber(metrics.sales_total)} note={`Cobertura: ${metrics.sales_coverage}/12 meses`} />
          <Metric label="Promedio mensual neto" value={displayNumber(metrics.sales_average)} />
        </div>
        <div className="sellers-chart-grid">
          <MonthlyChart title="Unidades por mes" points={monthly} field="units" coverage={metrics.units_coverage} />
          <MonthlyChart title="Ventas netas por mes" points={monthly} field="net_sales" coverage={metrics.sales_coverage} />
        </div>
        <article className="sellers-panel">
          <div className="sellers-panel-heading"><h2>Ventas por vendedor</h2><span>Hasta 20 vendedores</span></div>
          <RankingTable rows={ranking} />
        </article>
        <Indicators analysis={analysis} />
      </section>
    )
  }

  if (analysis.block === 'proveedores' && analysis.suppliers) {
    const { metrics, ranking } = analysis.suppliers
    return (
      <section className="sellers-results">
        <header className="sellers-results-heading">
          <div><p className="sellers-kicker">ANÁLISIS DE COMPRAS</p><h2>Indicadores de proveedores</h2><p>{analysis.source} · {analysis.rows.toLocaleString('es-ES')} filas analizadas</p></div>
          <span className="sellers-status sellers-status--active"><ShieldCheck size={14} /> Cálculo completado</span>
        </header>
        {analysis.more_rows_available && <p className="sellers-limit-note">La consulta SQL llegó al límite de filas. Los indicadores reflejan únicamente las filas leídas.</p>}
        {analysis.warnings.map((warning) => <p className="sellers-warning" key={warning}><AlertCircle size={15} />{warning}</p>)}
        <div className="sellers-kpi-grid sellers-kpi-grid--three">
          <Metric label="Compras registradas" value={displayNumber(metrics.purchases_total)} />
          <Metric label="Unidades compradas" value={displayNumber(metrics.units_total, 0)} />
          <Metric label="Proveedores con actividad" value={displayNumber(metrics.active_suppliers, 0)} />
        </div>
        <SupplierBars rows={ranking} />
        <article className="sellers-panel">
          <div className="sellers-panel-heading"><h2>Compras por proveedor</h2><span>Hasta 20 proveedores</span></div>
          <RankingTable rows={ranking} />
        </article>
        <Indicators analysis={analysis} />
      </section>
    )
  }
  return null
}

function Indicators({ analysis }: { analysis: SellersAnalysisResponse }) {
  return (
    <article className="sellers-panel">
      <div className="sellers-panel-heading"><h2>Indicadores y calidad de mapeo</h2></div>
      <div className="sellers-indicator-list">
        {analysis.indicators.map((item) => (
          <div className={item.habilitado ? 'sellers-indicator sellers-indicator--ready' : 'sellers-indicator'} key={item.indicador}>
            <span>{item.habilitado ? 'Disponible' : 'Pendiente'}</span><strong>{item.indicador}</strong><small>{item.motivo}</small>
          </div>
        ))}
      </div>
      {analysis.validation.tipos_invalidos.length > 0 && <p className="sellers-validation-note">Revisa los tipos de datos indicados en las advertencias antes de interpretar el resultado.</p>}
    </article>
  )
}

export default function SellersPage() {
  const { session } = useAuth()
  const accessToken = session?.access_token
  const [activeBlock, setActiveBlock] = useState<SellersBlock>('comercial')
  const [blocks, setBlocks] = useState<Record<SellersBlock, BlockState>>({
    comercial: emptyBlock(),
    proveedores: emptyBlock(),
  })
  const [connections, setConnections] = useState<RelatedConnection[]>([])
  const [catalog, setCatalog] = useState<RelatedCatalog | null>(null)
  const [connectionError, setConnectionError] = useState('')
  const [error, setError] = useState('')
  const [uploadBusy, setUploadBusy] = useState(false)
  const [analysisBusy, setAnalysisBusy] = useState(false)

  const active = blocks[activeBlock]
  const sourceColumns = active.sourceType === 'dataset'
    ? active.preview?.columns ?? []
    : active.sqlColumns.map((column) => column.Columna)

  function patchBlock(block: SellersBlock, patch: Partial<BlockState>) {
    setBlocks((current) => ({ ...current, [block]: { ...current[block], ...patch } }))
  }

  useEffect(() => {
    if (!accessToken) return
    let activeRequest = true
    void listRelatedConnections(accessToken)
      .then((items) => { if (activeRequest) setConnections(items) })
      .catch((requestError) => { if (activeRequest) setConnectionError(requestError instanceof Error ? requestError.message : 'No se pudieron leer las conexiones SQL.') })
    return () => { activeRequest = false }
  }, [accessToken])

  useEffect(() => {
    const current = blocks[activeBlock]
    if (!accessToken || current.sourceType !== 'sql' || !current.connectionId) {
      setCatalog(null)
      return
    }
    const controller = new AbortController()
    setCatalog(null)
    setConnectionError('')
    void getRelatedCatalog(current.connectionId, accessToken, current.schema, controller.signal)
      .then((result) => { if (!controller.signal.aborted) setCatalog(result) })
      .catch((requestError) => {
        if (!controller.signal.aborted) setConnectionError(requestError instanceof Error ? requestError.message : 'No se pudo consultar el catálogo SQL.')
      })
    return () => controller.abort()
  }, [accessToken, activeBlock, blocks[activeBlock].sourceType, blocks[activeBlock].connectionId, blocks[activeBlock].schema])

  useEffect(() => {
    const current = blocks[activeBlock]
    if (!accessToken || current.sourceType !== 'sql' || !current.connectionId || !current.table) {
      if (current.sourceType === 'sql') patchBlock(activeBlock, { sqlColumns: [] })
      return
    }
    let activeRequest = true
    setConnectionError('')
    void getRelatedTableColumns(current.connectionId, accessToken, current.table, current.schema)
      .then(async (columns) => {
        if (!activeRequest) return
        patchBlock(activeBlock, { sqlColumns: columns })
        const key = `sql:${current.connectionId}:${current.schema}:${current.table}`
        if (blocks[activeBlock].mappingSourceKey === key) return
        const suggestion = await suggestSellersMapping(activeBlock, columns.map((column) => column.Columna), accessToken)
        if (activeRequest) patchBlock(activeBlock, {
          fields: suggestion.fields,
          mapping: suggestion.mapping,
          mappingSourceKey: key,
          analysis: null,
        })
      })
      .catch((requestError) => { if (activeRequest) setConnectionError(requestError instanceof Error ? requestError.message : 'No se pudieron consultar las columnas SQL.') })
    return () => { activeRequest = false }
  }, [accessToken, activeBlock, blocks[activeBlock].sourceType, blocks[activeBlock].connectionId, blocks[activeBlock].schema, blocks[activeBlock].table])

  useEffect(() => {
    const datasetId = blocks.comercial.preview?.dataset_id
    if (!datasetId || !accessToken) return
    return () => { void deleteDataDataset(datasetId, accessToken).catch(() => undefined) }
  }, [accessToken, blocks.comercial.preview?.dataset_id])

  useEffect(() => {
    const datasetId = blocks.proveedores.preview?.dataset_id
    if (!datasetId || !accessToken) return
    return () => { void deleteDataDataset(datasetId, accessToken).catch(() => undefined) }
  }, [accessToken, blocks.proveedores.preview?.dataset_id])

  async function handleUpload() {
    if (!active.file || !accessToken) {
      setError('Selecciona un archivo CSV o Excel para continuar.')
      return
    }
    setUploadBusy(true)
    setError('')
    try {
      const preview = await uploadDataPreview(active.file, accessToken, { sheet: active.sheet, headerRow: active.headerRow })
      const suggestion = await suggestSellersMapping(activeBlock, preview.columns, accessToken)
      patchBlock(activeBlock, {
        preview,
        sheet: preview.selected_sheet ?? '',
        headerRow: preview.header_row,
        fields: suggestion.fields,
        mapping: suggestion.mapping,
        mappingSourceKey: `dataset:${preview.dataset_id}`,
        analysis: null,
      })
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo leer el archivo seleccionado.')
    } finally {
      setUploadBusy(false)
    }
  }

  async function handleAnalyze(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!accessToken) {
      setError('No se encontró una sesión válida. Inicia sesión de nuevo.')
      return
    }
    if (active.sourceType === 'dataset' && !active.preview) {
      setError('Carga primero un archivo para preparar la fuente de análisis.')
      return
    }
    if (active.sourceType === 'sql' && (!active.connectionId || !active.table)) {
      setError('Selecciona una conexión y una tabla SQL.')
      return
    }

    setAnalysisBusy(true)
    setError('')
    try {
      const result = await analyzeSellers({
        block: activeBlock,
        source_type: active.sourceType,
        ...(active.sourceType === 'dataset'
          ? { dataset_id: active.preview?.dataset_id }
          : { connection_id: active.connectionId, schema: active.schema || null, table: active.table }),
        mapping: active.mapping,
        ...(activeBlock === 'comercial' ? {
          historical_units_m12: active.historicalUnitsM12 || null,
          historical_units_m1: active.historicalUnitsM1 || null,
          historical_sales_m12: active.historicalSalesM12 || null,
          historical_sales_m1: active.historicalSalesM1 || null,
        } : {}),
      }, accessToken)
      patchBlock(activeBlock, { analysis: result })
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo analizar la fuente.')
    } finally {
      setAnalysisBusy(false)
    }
  }

  function changeSource(sourceType: SourceType) {
    setError('')
    patchBlock(activeBlock, {
      sourceType,
      file: null,
      preview: null,
      fields: [],
      mapping: {},
      mappingSourceKey: '',
      sqlColumns: [],
      analysis: null,
    })
  }

  const currentColumns = sourceColumns
  const tableOptions = catalog?.tables ?? []

  return (
    <section className="sellers-page">
      <header className="sellers-heading">
        <div><p className="eyebrow">AREX 2.0 · OPERACIÓN</p><h1>Vendedores y proveedores</h1><p>Indicadores calculados en Python a partir de fuentes reales.</p></div>
        <span className="sellers-status"><ShieldCheck size={14} /> Datos aislados por sesión</span>
      </header>

      <div className="sellers-tabs" role="tablist" aria-label="Tipo de análisis">
        <button type="button" role="tab" aria-selected={activeBlock === 'comercial'} className={activeBlock === 'comercial' ? 'is-selected' : ''} onClick={() => { setActiveBlock('comercial'); setError('') }}><BarChart3 size={15} />Comercial</button>
        <button type="button" role="tab" aria-selected={activeBlock === 'proveedores'} className={activeBlock === 'proveedores' ? 'is-selected' : ''} onClick={() => { setActiveBlock('proveedores'); setError('') }}><ShoppingBasket size={15} />Proveedores</button>
      </div>

      <section className="sellers-source-card">
        <div className="sellers-card-heading"><Database size={18} /><div><span className="sellers-kicker">FUENTE</span><h2>{activeBlock === 'comercial' ? 'Ventas y actividad comercial' : 'Compras y actividad de proveedores'}</h2></div></div>
        <div className="sellers-source-toggle">
          <button type="button" className={active.sourceType === 'dataset' ? 'is-selected' : ''} onClick={() => changeSource('dataset')}><FileSpreadsheet size={15} />Archivo</button>
          <button type="button" className={active.sourceType === 'sql' ? 'is-selected' : ''} onClick={() => changeSource('sql')}><Database size={15} />Conexión SQL</button>
        </div>

        {active.sourceType === 'dataset' ? (
          <div className="sellers-source-fields">
            <label className="sellers-file-picker"><Upload size={19} /><span><strong>{active.file?.name ?? 'Selecciona un archivo'}</strong><small>CSV, XLSX o XLSM · carga temporal</small></span><input type="file" accept=".csv,.xlsx,.xlsm" onChange={(event) => {
              patchBlock(activeBlock, { file: event.target.files?.[0] ?? null, preview: null, fields: [], mapping: {}, mappingSourceKey: '', analysis: null })
              setError('')
            }} /></label>
            {active.preview?.sheets.length ? <label className="sellers-control sellers-header-select"><span>Hoja Excel</span><select value={active.sheet} onChange={(event) => patchBlock(activeBlock, { sheet: event.target.value })}>{active.preview.sheets.map((sheet) => <option key={sheet} value={sheet}>{sheet}</option>)}</select></label> : null}
            <label className="sellers-control sellers-header-select"><span>Fila de encabezados</span><input type="number" min={1} max={50} value={active.headerRow} onChange={(event) => patchBlock(activeBlock, { headerRow: Math.max(1, Number(event.target.value) || 1) })} /></label>
            <button type="button" className="sellers-button" disabled={!active.file || uploadBusy} onClick={() => void handleUpload()}>{uploadBusy ? <LoaderCircle className="sellers-spin" size={15} /> : <Upload size={15} />}{active.preview ? 'Actualizar fuente' : 'Leer archivo'}</button>
            <p className="sellers-source-note">El archivo se analiza en memoria temporal y se elimina al salir de esta página o al vencer la sesión.</p>
            {active.preview && <p className="sellers-source-note">Fuente cargada: {active.preview.filename} · {active.preview.rows.toLocaleString('es-ES')} filas · muestra de {active.preview.preview_limit} filas.</p>}
          </div>
        ) : (
          <div className="sellers-source-fields sellers-sql-fields">
            {!connections.length ? <div className="sellers-connection-empty"><Database size={18} /><span>No hay conexiones web activas.</span><Link to="/tablas-relacionadas">Abrir Tablas relacionadas para conectar</Link></div> : <>
              <label className="sellers-control"><span>Conexión existente</span><select value={active.connectionId} onChange={(event) => patchBlock(activeBlock, { connectionId: event.target.value, schema: '', table: '', sqlColumns: [], fields: [], mapping: {}, mappingSourceKey: '', analysis: null })}><option value="">Selecciona una conexión</option>{connections.map((connection) => <option key={connection.connection_id} value={connection.connection_id}>{connection.label} · {connection.motor}</option>)}</select></label>
              {active.connectionId && <label className="sellers-control"><span>Esquema</span><select value={active.schema} onChange={(event) => patchBlock(activeBlock, { schema: event.target.value, table: '', sqlColumns: [], fields: [], mapping: {}, mappingSourceKey: '', analysis: null })}><option value="">Predeterminado</option>{(catalog?.schemas ?? []).map((schema) => <option key={schema} value={schema}>{schema}</option>)}</select></label>}
              {active.connectionId && <label className="sellers-control"><span>Tabla o vista</span><select value={active.table} onChange={(event) => patchBlock(activeBlock, { table: event.target.value, sqlColumns: [], fields: [], mapping: {}, mappingSourceKey: '', analysis: null })}><option value="">Selecciona tabla</option>{tableOptions.map((item) => <option key={item.name} value={item.name}>{item.name} · {item.kind === 'view' ? 'vista' : 'tabla'}</option>)}</select></label>}
            </>}
            {connectionError && <p className="sellers-inline-error">{connectionError}</p>}
            <p className="sellers-source-note">Se consultan solo columnas mapeadas y un máximo de 5.000 filas; las credenciales no se guardan en este módulo.</p>
          </div>
        )}

        {currentColumns.length > 0 && active.fields.length > 0 && (
          <form className="sellers-mapping" onSubmit={handleAnalyze}>
            <div className="sellers-mapping-heading"><div><span className="sellers-kicker">CONFIGURACIÓN</span><h2>Mapeo de campos</h2></div><span>{currentColumns.length} columnas disponibles</span></div>
            <div className="sellers-mapping-grid">
              {active.fields.map((field) => <label className="sellers-control" key={field.key}><span>{field.label}<small>{field.level} · {field.type}</small></span><select value={active.mapping[field.key] ?? ''} onChange={(event) => patchBlock(activeBlock, { mapping: { ...active.mapping, [field.key]: event.target.value || null }, analysis: null })}><option value="">— Sin asignar —</option>{currentColumns.map((column) => <option key={column} value={column}>{column}</option>)}</select></label>)}
            </div>
            {activeBlock === 'comercial' && <div className="sellers-history">
              <div><strong>Histórico mensual opcional</strong><small>Mapea los extremos M.12 y M.1; el motor detecta los meses intermedios según sus nombres.</small></div>
              <div className="sellers-history-grid">
                <label className="sellers-control"><span>Unidades · M.12</span><select value={active.historicalUnitsM12} onChange={(event) => patchBlock(activeBlock, { historicalUnitsM12: event.target.value, analysis: null })}><option value="">Sin histórico</option>{currentColumns.map((column) => <option key={column} value={column}>{column}</option>)}</select></label>
                <label className="sellers-control"><span>Unidades · M.1</span><select value={active.historicalUnitsM1} onChange={(event) => patchBlock(activeBlock, { historicalUnitsM1: event.target.value, analysis: null })}><option value="">Sin histórico</option>{currentColumns.map((column) => <option key={column} value={column}>{column}</option>)}</select></label>
                <label className="sellers-control"><span>Ventas netas · M.12</span><select value={active.historicalSalesM12} onChange={(event) => patchBlock(activeBlock, { historicalSalesM12: event.target.value, analysis: null })}><option value="">Sin histórico</option>{currentColumns.map((column) => <option key={column} value={column}>{column}</option>)}</select></label>
                <label className="sellers-control"><span>Ventas netas · M.1</span><select value={active.historicalSalesM1} onChange={(event) => patchBlock(activeBlock, { historicalSalesM1: event.target.value, analysis: null })}><option value="">Sin histórico</option>{currentColumns.map((column) => <option key={column} value={column}>{column}</option>)}</select></label>
              </div>
            </div>}
            <div className="sellers-form-footer"><p>El análisis aplica las reglas de cálculo del módulo Python existente.</p><button className="sellers-button" type="submit" disabled={analysisBusy}>{analysisBusy ? <LoaderCircle className="sellers-spin" size={15} /> : <BarChart3 size={15} />}{analysisBusy ? 'Analizando…' : 'Analizar fuente'}</button></div>
          </form>
        )}
        {connectionError && active.sourceType === 'sql' && !connections.length && <p className="sellers-inline-error">{connectionError}</p>}
        {active.preview?.preview.length ? <details className="sellers-preview"><summary>Ver muestra real de la fuente ({Math.min(5, active.preview.preview.length)} filas)</summary><div className="sellers-table-scroll"><RankingTable rows={active.preview.preview.slice(0, 5)} /></div></details> : null}
        {active.sourceType === 'sql' && active.sqlColumns.length > 0 && <details className="sellers-preview"><summary>Metadatos de columnas de la tabla SQL</summary><ul>{active.sqlColumns.map((column) => <li key={column.Columna}><strong>{column.Columna}</strong><span>{column['Tipo de dato']}</span></li>)}</ul></details>}
      </section>

      {error && <div className="sellers-error"><AlertCircle size={16} /><span>{error}</span></div>}
      {active.analysis && <SellersResults analysis={active.analysis} />}
      {!active.analysis && !error && <div className="sellers-waiting"><div><BarChart3 size={23} /></div><h2>Preparado para analizar datos reales</h2><p>Selecciona una fuente, revisa el mapeo y ejecuta el análisis. No se mostrarán cifras hasta que el backend procese una fuente válida.</p></div>}
    </section>
  )
}