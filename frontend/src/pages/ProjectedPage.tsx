import { useEffect, useState, type FormEvent } from 'react'
import { AlertCircle, BarChart3, ChevronLeft, ChevronRight, Database, Download, FileSpreadsheet, LoaderCircle, Search, Settings2, ShieldCheck, Upload } from 'lucide-react'
import { Link } from 'react-router-dom'

import {
  calculateProjected,
  deleteDataDataset,
  deleteProjectedResult,
  exportProjectedResult,
  getRelatedCatalog,
  inspectProjectedSql,
  listRelatedConnections,
  queryProjectedResult,
  uploadDataPreview,
  type DataPreviewResponse,
  type ProjectedCalculationResponse,
  type ProjectedConfig,
  type ProjectedRequest,
  type ProjectedQueryResponse,
  type ProjectedSqlInspection,
  type RelatedCatalog,
  type RelatedConnection,
} from '../api/client'
import { useAuth } from '../auth/AuthProvider'
import '../styles/projected.css'

type SourceType = 'dataset' | 'sql'
type Mapping = Record<string, string | null>

const MAPPING_FIELDS = [
  { key: 'codigo', label: 'Código / SKU' },
  { key: 'descripcion', label: 'Descripción' },
  { key: 'similar', label: 'Código similar / equivalencia' },
  { key: 'stock', label: 'Stock actual' },
  { key: 'transito', label: 'Tránsito' },
  { key: 'compra', label: 'Compras abiertas (informativo)' },
  { key: 'pendiente_despacho', label: 'Pendiente de despacho' },
  { key: 'min_pedido_proveedor', label: 'Mínimo por proveedor' },
  { key: 'multiplo_proveedor', label: 'Múltiplo del proveedor' },
  { key: 'minimo', label: 'Stock mínimo' },
  { key: 'maximo', label: 'Stock máximo' },
  { key: 'leadtime', label: 'Lead time (días)' },
  { key: 'venta_prom', label: 'Venta promedio mensual' },
  { key: 'prediccion', label: 'Predicción mensual' },
  { key: 'costo', label: 'Costo unitario' },
  { key: 'precio_venta', label: 'Precio de venta' },
  { key: 'abc_sistema', label: 'Categoría ABC del sistema' },
  { key: 'marca', label: 'Marca' },
  { key: 'numero_interno', label: 'Número interno' },
  { key: 'fecha_llegada', label: 'Fecha prevista de llegada' },
  { key: 'descripcion_en', label: 'Descripción en inglés' },
] as const

const DEFAULT_CONFIG: ProjectedConfig = {
  agrupar: true,
  consolidar_equivalentes: false,
  usar_efectividad: true,
  efectividad_min: 50,
  usar_pendiente: true,
  usar_abc: true,
  abc_base: 'Unidades vendidas',
  abc_origen: 'Calculada por Arex',
  hist: 12,
  ventas_ultimo: null,
  ventas_actual: null,
  seguridad: 20,
  servicio: 95,
  leadtime: 7,
  usar_maximo: true,
  transito_en_stock: false,
}

const DETAIL_FILTERS = [
  { key: 'marca', label: 'Marcas', all: 'Todas las marcas' },
  { key: 'categoria_abc', label: 'Categoría ABC', all: 'Todas las categorías' },
  { key: 'familia', label: 'Familia', all: 'Todas las familias' },
] as const

function displayValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'object') return JSON.stringify(value) ?? String(value)
  return String(value)
}

function formatNumber(value: number): string {
  return value.toLocaleString('es-ES', { maximumFractionDigits: 2 })
}

function downloadFile(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1_000)
}

export default function ProjectedPage() {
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
  const [inspection, setInspection] = useState<ProjectedSqlInspection | null>(null)
  const [mapping, setMapping] = useState<Mapping>({})
  const [config, setConfig] = useState<ProjectedConfig>(DEFAULT_CONFIG)
  const [calculation, setCalculation] = useState<ProjectedCalculationResponse | null>(null)
  const [query, setQuery] = useState<ProjectedQueryResponse | null>(null)
  const [search, setSearch] = useState('')
  const [onlyPurchase, setOnlyPurchase] = useState(false)
  const [filters, setFilters] = useState({ marca: '', categoria_abc: '', familia: '' })
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(100)
  const [busy, setBusy] = useState(false)
  const [tableBusy, setTableBusy] = useState(false)
  const [exportBusy, setExportBusy] = useState<'csv' | 'xlsx' | null>(null)
  const [error, setError] = useState('')
  const [sourceError, setSourceError] = useState('')
  const [tableError, setTableError] = useState('')

  const datasetReady = Boolean(preview?.dataset_id)
    && sheet === (preview?.selected_sheet ?? '')
    && headerRow === preview?.header_row
  const availableColumns = sourceType === 'dataset'
    ? (datasetReady ? preview?.columns ?? [] : [])
    : (inspection?.columns ?? [])

  useEffect(() => {
    if (!accessToken) return
    let active = true
    void listRelatedConnections(accessToken)
      .then((items) => { if (active) setConnections(items) })
      .catch((requestError) => {
        if (active) setSourceError(requestError instanceof Error ? requestError.message : 'No se pudieron consultar las conexiones SQL.')
      })
    return () => { active = false }
  }, [accessToken])

  useEffect(() => {
    if (!accessToken || sourceType !== 'sql' || !connectionId) {
      setCatalog(null)
      return
    }
    const controller = new AbortController()
    setSourceError('')
    void getRelatedCatalog(connectionId, accessToken, schema, controller.signal)
      .then((result) => setCatalog(result))
      .catch((requestError) => {
        if (!controller.signal.aborted) setSourceError(requestError instanceof Error ? requestError.message : 'No se pudo consultar el catálogo SQL.')
      })
    return () => controller.abort()
  }, [accessToken, sourceType, connectionId, schema])

  useEffect(() => {
    if (!accessToken || sourceType !== 'sql' || !connectionId || !table) {
      setInspection(null)
      return
    }
    const controller = new AbortController()
    setInspection(null)
    setSourceError('')
    void inspectProjectedSql(accessToken, { connection_id: connectionId, schema: schema || null, table }, controller.signal)
      .then((result) => {
        setInspection(result)
        setMapping(result.mapping)
      })
      .catch((requestError) => {
        if (!controller.signal.aborted) setSourceError(requestError instanceof Error ? requestError.message : 'No se pudieron consultar las columnas SQL.')
      })
    return () => controller.abort()
  }, [accessToken, sourceType, connectionId, schema, table])

  useEffect(() => {
    const datasetId = preview?.dataset_id
    if (!datasetId || !accessToken) return
    return () => { void deleteDataDataset(datasetId, accessToken).catch(() => undefined) }
  }, [preview?.dataset_id, accessToken])

  useEffect(() => {
    const resultId = calculation?.result_id
    if (!resultId || !accessToken) return
    return () => { void deleteProjectedResult(resultId, accessToken).catch(() => undefined) }
  }, [calculation?.result_id, accessToken])

  useEffect(() => {
    const resultId = calculation?.result_id
    if (!resultId || !accessToken) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      setTableBusy(true)
      setTableError('')
      void queryProjectedResult(
        resultId,
        accessToken,
        { search, onlyPurchase, page, pageSize, filters },
        controller.signal,
      )
        .then((result) => setQuery(result))
        .catch((requestError) => {
          if (!controller.signal.aborted) setTableError(requestError instanceof Error ? requestError.message : 'No se pudo consultar el resultado.')
        })
        .finally(() => { if (!controller.signal.aborted) setTableBusy(false) })
    }, search ? 250 : 0)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [calculation?.result_id, accessToken, search, onlyPurchase, page, pageSize, filters])

  function invalidateCalculation() {
    setCalculation(null)
    setQuery(null)
    setTableError('')
  }

  function updateMapping(role: string, value: string) {
    setMapping((current) => ({ ...current, [role]: value || null }))
    invalidateCalculation()
  }

  function updateConfig<K extends keyof ProjectedConfig>(key: K, value: ProjectedConfig[K]) {
    setConfig((current) => ({ ...current, [key]: value }))
    invalidateCalculation()
  }

  function resetSalesColumns() {
    setConfig((current) => ({ ...current, ventas_ultimo: null, ventas_actual: null }))
  }

  function changeSourceType(next: SourceType) {
    if (sourceType !== next) {
      setSourceType(next)
      resetSalesColumns()
    }
    setSourceError('')
    invalidateCalculation()
  }

  async function handleUpload() {
    if (!file || !accessToken) {
      setError('Selecciona un archivo CSV o Excel para continuar.')
      return
    }
    setUploadBusy(true)
    setError('')
    invalidateCalculation()
    try {
      const result = await uploadDataPreview(file, accessToken, { sheet, headerRow })
      setPreview(result)
      setSheet(result.selected_sheet ?? '')
      setHeaderRow(result.header_row)
      setMapping(result.mapping)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo procesar el archivo.')
    } finally {
      setUploadBusy(false)
    }
  }

  async function calculate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    if (!accessToken) {
      setError('No se encontró una sesión válida. Vuelve a iniciar sesión.')
      return
    }

    let request: ProjectedRequest
    if (sourceType === 'dataset') {
      if (!datasetReady || !preview?.dataset_id) {
        setError('Procesa el archivo con la hoja y fila de encabezado seleccionadas antes del cálculo.')
        return
      }
      request = { source_type: 'dataset' as const, dataset_id: preview.dataset_id, mapping, config }
    } else {
      if (!connectionId || !table || !inspection) {
        setError('Selecciona una conexión y tabla SQL, y espera a que se carguen sus columnas.')
        return
      }
      request = { source_type: 'sql' as const, connection_id: connectionId, schema: schema || null, table, mapping, config }
    }

    setBusy(true)
    invalidateCalculation()
    setPage(1)
    setSearch('')
    setOnlyPurchase(false)
    try {
      const result = await calculateProjected(request, accessToken)
      setCalculation(result)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo calcular Proyectado.')
    } finally {
      setBusy(false)
    }
  }

  async function exportResult(format: 'csv' | 'xlsx') {
    if (!calculation || !accessToken) return
    setExportBusy(format)
    setError('')
    try {
      // Exportación deliberadamente independiente de la página y de los filtros visibles.
      const blob = await exportProjectedResult(calculation.result_id, accessToken, {
        format, search: '', onlyPurchase: false,
        filters: { marca: '', categoria_abc: '', familia: '' },
      })
      downloadFile(blob, format === 'csv' ? 'arex_proyectado.csv' : 'arex_proyectado.xlsx')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo exportar el resultado.')
    } finally {
      setExportBusy(null)
    }
  }

  return (
    <section className="projected-page">
      <header className="projected-heading">
        <div>
          <p className="eyebrow">AREX 2.0 · PLANIFICACIÓN DE COMPRAS</p>
          <h1>Proyectado</h1>
          <p>Calcula sugerencias de compra con el motor analítico Python y tus datos reales.</p>
        </div>
        <span className={`projected-status${calculation ? ' projected-status--active' : ''}`}>
          <BarChart3 size={15} />{calculation ? 'Cálculo listo' : 'Esperando fuente'}
        </span>
      </header>

      <form className="projected-source-card" onSubmit={calculate}>
        <div className="projected-card-heading">
          <div><span className="projected-kicker">FUENTE DE INVENTARIO Y VENTAS</span><h2>Origen de información</h2></div>
          <ShieldCheck size={19} aria-hidden="true" />
        </div>
        <div className="projected-source-toggle" role="group" aria-label="Tipo de fuente">
          <button type="button" className={sourceType === 'dataset' ? 'is-selected' : ''} onClick={() => changeSourceType('dataset')}>
            <FileSpreadsheet size={16} />Archivo Excel / CSV
          </button>
          <button type="button" className={sourceType === 'sql' ? 'is-selected' : ''} onClick={() => changeSourceType('sql')}>
            <Database size={16} />Conexión SQL
          </button>
        </div>

        {sourceType === 'dataset' ? (
          <div className="projected-source-fields">
            <label className="projected-file-picker">
              <Upload size={19} />
              <span><strong>{file?.name ?? 'Seleccionar archivo'}</strong><small>CSV, XLSX o XLSM · carga temporal</small></span>
              <input type="file" accept=".csv,.xlsx,.xlsm" onChange={(event) => {
                setFile(event.target.files?.[0] ?? null)
                setPreview(null)
                setSheet('')
                setHeaderRow(1)
                setMapping({})
                resetSalesColumns()
                invalidateCalculation()
                setError('')
              }} />
            </label>
            {preview?.sheets.length ? (
              <label className="projected-control">Hoja de cálculo
                <select value={sheet} onChange={(event) => { setSheet(event.target.value); setMapping({}); resetSalesColumns(); invalidateCalculation() }}>
                  {preview.sheets.map((item) => <option key={item} value={item}>{item}</option>)}
                </select>
              </label>
            ) : null}
            <label className="projected-control projected-header-row">Fila de encabezado
              <input type="number" min={1} max={50} value={headerRow} onChange={(event) => { setHeaderRow(Number(event.target.value)); setMapping({}); resetSalesColumns(); invalidateCalculation() }} />
            </label>
            <button type="button" className="projected-button projected-button--secondary" disabled={!file || uploadBusy} onClick={() => void handleUpload()}>
              {uploadBusy ? <LoaderCircle className="projected-spin" size={16} /> : <Upload size={16} />}
              {preview ? 'Procesar selección' : 'Procesar archivo'}
            </button>
            {preview ? <p className="projected-source-note">{preview.filename} · {preview.rows.toLocaleString('es-ES')} filas · fuente temporal vinculada a tu sesión.</p> : null}
          </div>
        ) : (
          <div className="projected-source-fields">
            {connections.length ? (
              <>
                <label className="projected-control">Conexión activa
                  <select value={connectionId} onChange={(event) => {
                    setConnectionId(event.target.value)
                    setSchema('')
                    setTable('')
                    setInspection(null)
                    setMapping({})
                    resetSalesColumns()
                    invalidateCalculation()
                  }}>
                    <option value="">Selecciona conexión</option>
                    {connections.map((connection) => <option key={connection.connection_id} value={connection.connection_id}>{connection.label}</option>)}
                  </select>
                </label>
                {catalog?.schemas.length ? (
                  <label className="projected-control">Esquema
                    <select value={schema} onChange={(event) => {
                      setSchema(event.target.value)
                      setTable('')
                      setInspection(null)
                      setMapping({})
                      resetSalesColumns()
                      invalidateCalculation()
                    }}>
                      <option value="">Esquema predeterminado</option>
                      {catalog.schemas.map((item) => <option key={item} value={item}>{item}</option>)}
                    </select>
                  </label>
                ) : null}
                <label className="projected-control">Tabla o vista
                  <select value={table} onChange={(event) => {
                    setTable(event.target.value)
                    setInspection(null)
                    setMapping({})
                    resetSalesColumns()
                    invalidateCalculation()
                  }}>
                    <option value="">Selecciona tabla</option>
                    {(catalog?.tables ?? []).map((item) => <option key={item.name} value={item.name}>{item.name}{item.kind === 'view' ? ' · vista' : ''}</option>)}
                  </select>
                </label>
                {table && !inspection && !sourceError ? <span className="projected-source-note">Consultando columnas disponibles…</span> : null}
              </>
            ) : (
              <div className="projected-connection-empty">
                <Database size={18} />
                <span>Abre primero una conexión SQL en <Link to="/tablas-relacionadas">Tablas relacionadas</Link>.</span>
              </div>
            )}
            {sourceError ? <p className="projected-inline-error">{sourceError}</p> : null}
          </div>
        )}

        <details className="projected-details" open>
          <summary><span><Settings2 size={16} /> Asignación de columnas</span><small>Verifica los campos detectados antes de calcular.</small></summary>
          {availableColumns.length ? (
            <>
              <div className="projected-mapping-grid">
                {MAPPING_FIELDS.map(({ key, label }) => (
                  <label className="projected-control" key={key}>{label}
                    <select value={mapping[key] ?? ''} onChange={(event) => updateMapping(key, event.target.value)}>
                      <option value="">Sin asignar</option>
                      {availableColumns.map((column) => <option key={column} value={column}>{column}</option>)}
                    </select>
                  </label>
                ))}
              </div>
              <p className="projected-source-note">Las columnas M.12…M.1 se detectan automáticamente; puedes fijar los extremos del histórico en los parámetros.</p>
            </>
          ) : <p className="projected-source-note">Procesa un archivo o elige una tabla para asignar sus columnas.</p>}
        </details>

        <details className="projected-details">
          <summary><span><Settings2 size={16} /> Parámetros de cálculo</span><small>Valores iniciales equivalentes a Streamlit.</small></summary>
          <div className="projected-options-grid">
            <label className="projected-control">Meses de histórico
              <select value={config.hist} onChange={(event) => updateConfig('hist', Number(event.target.value) as ProjectedConfig['hist'])}>
                {[3, 6, 12, 18, 24].map((months) => <option key={months} value={months}>{months} meses</option>)}
              </select>
            </label>
            <label className="projected-control">Último mes del histórico (M.12)
              <select value={config.ventas_ultimo ?? ''} onChange={(event) => updateConfig('ventas_ultimo', event.target.value || null)}>
                <option value="">Detección automática</option>
                {availableColumns.map((column) => <option key={column} value={column}>{column}</option>)}
              </select>
            </label>
            <label className="projected-control">Mes actual (M.1)
              <select value={config.ventas_actual ?? ''} onChange={(event) => updateConfig('ventas_actual', event.target.value || null)}>
                <option value="">Detección automática</option>
                {availableColumns.map((column) => <option key={column} value={column}>{column}</option>)}
              </select>
            </label>
            <label className="projected-control">Lead time predeterminado (días)
              <input type="number" min={0} max={365} value={config.leadtime} onChange={(event) => updateConfig('leadtime', Number(event.target.value))} />
            </label>
            <label className="projected-control">Factor de seguridad (%)
              <input type="number" min={0} max={100} value={config.seguridad} onChange={(event) => updateConfig('seguridad', Number(event.target.value))} />
            </label>
            <label className="projected-control">Nivel de servicio (%)
              <input type="number" min={80} max={99} value={config.servicio} onChange={(event) => updateConfig('servicio', Number(event.target.value))} />
            </label>
            <label className="projected-control">Efectividad mínima (%)
              <input type="number" min={0} max={100} value={config.efectividad_min} onChange={(event) => updateConfig('efectividad_min', Number(event.target.value))} />
            </label>
            <label className="projected-control">Base ABC
              <select value={config.abc_base} onChange={(event) => updateConfig('abc_base', event.target.value as ProjectedConfig['abc_base'])}>
                <option>Unidades vendidas</option><option>Rentabilidad</option>
              </select>
            </label>
            <label className="projected-control">Origen de categoría ABC
              <select value={config.abc_origen} onChange={(event) => updateConfig('abc_origen', event.target.value as ProjectedConfig['abc_origen'])}>
                <option>Calculada por Arex</option><option>Sistema</option>
              </select>
            </label>
          </div>
          <div className="projected-check-grid">
            <label><input type="checkbox" checked={config.agrupar} onChange={(event) => updateConfig('agrupar', event.target.checked)} /> Agrupar códigos repetidos</label>
            <label><input type="checkbox" checked={config.consolidar_equivalentes} onChange={(event) => updateConfig('consolidar_equivalentes', event.target.checked)} /> Consolidar equivalencias</label>
            <label><input type="checkbox" checked={config.usar_efectividad} onChange={(event) => updateConfig('usar_efectividad', event.target.checked)} /> Evaluar efectividad de ventas</label>
            <label><input type="checkbox" checked={config.usar_pendiente} onChange={(event) => updateConfig('usar_pendiente', event.target.checked)} /> Considerar pendiente de despacho</label>
            <label><input type="checkbox" checked={config.transito_en_stock} onChange={(event) => updateConfig('transito_en_stock', event.target.checked)} /> Considerar tránsito como stock</label>
            <label><input type="checkbox" checked={config.usar_abc} onChange={(event) => updateConfig('usar_abc', event.target.checked)} /> Calcular categoría ABC</label>
          </div>
        </details>

        <div className="projected-form-footer">
          <p>El cálculo se ejecuta en Python y no modifica la fuente.</p>
          <button type="submit" className="projected-button" disabled={busy || uploadBusy || (sourceType === 'dataset' ? !datasetReady : !inspection)}>
            {busy ? <LoaderCircle className="projected-spin" size={16} /> : <BarChart3 size={16} />}
            {busy ? 'Calculando…' : 'Calcular sugeridos'}
          </button>
        </div>
      </form>

      {error ? <div className="projected-error" role="alert"><AlertCircle size={16} />{error}</div> : null}

      {calculation ? (
        <section className="projected-results" aria-live="polite">
          <header className="projected-results-heading">
            <div><p className="projected-kicker">RESULTADO REAL · {calculation.source}</p><h2>Planificación de compra</h2><p>{calculation.source_rows.toLocaleString('es-ES')} filas consultadas · {calculation.source_type === 'sql' ? 'conexión SQL de solo lectura' : 'archivo temporal'}.</p></div>
            <span className="projected-status projected-status--active"><BarChart3 size={14} />{calculation.summary.items_analyzed.toLocaleString('es-ES')} artículos</span>
          </header>
          {calculation.more_rows_available || calculation.warnings.length ? (
            <div className="projected-limit-note">
              {calculation.warnings.map((warning) => <p key={warning}>{warning}</p>)}
              {calculation.more_rows_available ? <p>Esta proyección es una muestra limitada; amplía la consulta desde la fuente para analizar todos los registros.</p> : null}
            </div>
          ) : null}
          <div className="projected-kpi-grid">
            <article className="projected-kpi"><span>Artículos analizados</span><strong>{formatNumber(calculation.summary.items_analyzed)}</strong><small>Después de las reglas de agrupación</small></article>
            <article className="projected-kpi projected-kpi--accent"><span>Artículos con sugerido</span><strong>{formatNumber(calculation.summary.items_to_buy)}</strong><small>Unidades sugeridas &gt; 0</small></article>
            <article className="projected-kpi"><span>Unidades sugeridas</span><strong>{formatNumber(calculation.summary.suggested_units)}</strong><small>Resultado del motor de compra</small></article>
            <article className="projected-kpi projected-kpi--warning"><span>Baja efectividad</span><strong>{formatNumber(calculation.summary.low_effectiveness)}</strong><small>Inferior al umbral configurado</small></article>
          </div>

          <section className="projected-table-card">
            <div className="projected-table-toolbar">
              <div><h2>Detalle de artículos</h2><p>Filtra y pagina los resultados en el servidor.</p></div>
              <div className="projected-downloads">
                <button type="button" className="projected-button projected-button--secondary" disabled={Boolean(exportBusy)} onClick={() => void exportResult('xlsx')}>
                  {exportBusy === 'xlsx' ? <LoaderCircle className="projected-spin" size={15} /> : <Download size={15} />} Excel
                </button>
                <button type="button" className="projected-button projected-button--secondary" disabled={Boolean(exportBusy)} onClick={() => void exportResult('csv')}>
                  {exportBusy === 'csv' ? <LoaderCircle className="projected-spin" size={15} /> : <Download size={15} />} CSV
                </button>
              </div>
            </div>
            <div className="projected-filters">
              <label className="projected-search"><Search size={16} /><input type="search" value={search} placeholder="Buscar código, descripción o valor…" onChange={(event) => { setSearch(event.target.value); setPage(1) }} /></label>
              <label className="projected-only-purchase"><input type="checkbox" checked={onlyPurchase} onChange={(event) => { setOnlyPurchase(event.target.checked); setPage(1) }} /> Solo artículos con sugerido</label>
              {DETAIL_FILTERS.map(({ key, label, all }) => (
                <label className="projected-page-size" key={key}>{label}
                  <select value={filters[key]} onChange={(event) => { setFilters((current) => ({ ...current, [key]: event.target.value })); setPage(1) }}>
                    <option value="">{all}</option>
                    {[...(query?.filter_options?.[key] ?? []), ...(filters[key] && !(query?.filter_options?.[key] ?? []).some((option) => option.toLocaleLowerCase() === filters[key].toLocaleLowerCase()) ? [filters[key]] : [])].map((option) => <option key={option} value={option}>{option}</option>)}
                  </select>
                </label>
              ))}
              <label className="projected-page-size">Filas
                <select value={pageSize} onChange={(event) => { setPageSize(Number(event.target.value)); setPage(1) }}>
                  {[25, 50, 100, 250, 500].map((size) => <option key={size} value={size}>{size}</option>)}
                  <option value={0}>Todas</option>
                </select>
              </label>
            </div>
            {tableError ? <div className="projected-inline-error" role="alert">{tableError}</div> : null}
            <div className="projected-table-wrap" aria-busy={tableBusy}>
              {tableBusy && !query ? <div className="projected-table-loading"><LoaderCircle className="projected-spin" size={18} /> Cargando filas…</div> : null}
              {query && !query.records.length ? <div className="projected-table-empty">No hay filas que coincidan con los filtros.</div> : null}
              {query?.records.length ? (
                <table className="projected-table">
                  <thead><tr>{query.columns.map((column) => <th key={column}>{column}</th>)}</tr></thead>
                  <tbody>{query.records.map((record, rowIndex) => (
                    <tr key={`${query.page}-${rowIndex}`}>
                      {query.columns.map((column) => <td key={column}>{displayValue(record[column])}</td>)}
                    </tr>
                  ))}</tbody>
                </table>
              ) : null}
            </div>
            <div className="projected-pagination">
              <span>{query ? `Mostrando ${query.total_rows ? ((query.page - 1) * query.page_size + 1).toLocaleString('es-ES') : 0}–${Math.min(query.page * query.page_size, query.total_rows).toLocaleString('es-ES')} de ${query.total_rows.toLocaleString('es-ES')} artículos` : 'Consultando resultado…'}</span>
              <div>
                <button type="button" aria-label="Página anterior" disabled={!query || page <= 1 || tableBusy} onClick={() => setPage((current) => Math.max(1, current - 1))}><ChevronLeft size={16} /></button>
                <span>{query ? `${query.total_pages ? page : 0} / ${query.total_pages}` : '—'}</span>
                <button type="button" aria-label="Página siguiente" disabled={!query || page >= query.total_pages || tableBusy} onClick={() => setPage((current) => current + 1)}><ChevronRight size={16} /></button>
              </div>
            </div>
          </section>
        </section>
      ) : (
        <div className="projected-waiting">
          <div><BarChart3 size={21} /></div>
          <h2>Proyección pendiente</h2>
          <p>Selecciona una carga temporal o una conexión SQL, verifica los campos y ejecuta el cálculo para ver resultados reales.</p>
        </div>
      )}
    </section>
  )
}
