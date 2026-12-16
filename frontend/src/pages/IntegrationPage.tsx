import { useEffect, useRef, useState, type ChangeEvent, type FormEvent } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Download,
  FileSpreadsheet,
  GitMerge,
  LoaderCircle,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
  Upload,
} from 'lucide-react'

import {
  createIntegrationSession,
  deleteIntegrationSession,
  diagnoseIntegration,
  executeIntegration,
  exportIntegrationResult,
  getIntegrationResultPage,
  readIntegrationSource,
  type IntegrationAnalysisResponse,
  type IntegrationConnector,
  type IntegrationDiagnostic,
  type IntegrationDuplicatePolicy,
  type IntegrationMethod,
  type IntegrationOperationRequest,
  type IntegrationResultResponse,
  type IntegrationSession,
  type IntegrationSource,
  type IntegrationSourceConfig,
} from '../api/client'
import { useAuth } from '../auth/AuthProvider'
import '../styles/integration.css'

type SourceSettings = { sheet: string; headerRow: string }
type Action = 'upload' | 'read' | 'diagnose' | 'execute' | 'page' | 'export' | null

function createSourceConfig(principal: IntegrationSource, source: IntegrationSource): IntegrationSourceConfig {
  const shared = source.columns.find((column) => principal.columns.includes(column))
  const firstPrincipal = principal.columns[0] ?? ''
  const firstSource = source.columns[0] ?? ''
  const sourceConnector = shared ?? firstSource
  const columns = source.columns.filter((column) => column !== sourceConnector)
  return {
    source_id: source.source_id,
    connectors: [{ principal_column: shared ?? firstPrincipal, source_column: sourceConnector }],
    columns: columns.length ? columns : source.columns.slice(0, 1),
    duplicate_policy: 'all',
  }
}

function createSourceConfigs(
  sources: IntegrationSource[],
  principalId: string,
): Record<string, IntegrationSourceConfig> {
  const principal = sources.find((source) => source.source_id === principalId)
  if (!principal) return {}
  return Object.fromEntries(
    sources
      .filter((source) => source.source_id !== principalId)
      .map((source) => [source.source_id, createSourceConfig(principal, source)]),
  )
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'object') return JSON.stringify(value) ?? String(value)
  return String(value)
}

function DataTable({ columns, records }: { columns: string[]; records: Array<Record<string, unknown>> }) {
  return (
    <div className="integration-table-wrap">
      <table className="integration-table">
        <thead><tr>{columns.map((column) => <th key={column}>{column}</th>)}</tr></thead>
        <tbody>
          {records.length ? records.map((record, rowIndex) => (
            <tr key={rowIndex}>{columns.map((column) => <td key={column} title={formatValue(record[column])}>{formatValue(record[column])}</td>)}</tr>
          )) : <tr><td className="integration-no-rows" colSpan={Math.max(columns.length, 1)}>No hay filas para mostrar.</td></tr>}
        </tbody>
      </table>
    </div>
  )
}

function downloadBlob(blob: Blob, filename: string) {
  const objectUrl = window.URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = objectUrl
  link.download = filename
  document.body.append(link)
  link.click()
  link.remove()
  window.setTimeout(() => window.URL.revokeObjectURL(objectUrl), 1000)
}

export default function IntegrationPage() {
  const { session } = useAuth()
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const accessTokenRef = useRef(session?.access_token)
  accessTokenRef.current = session?.access_token

  const [files, setFiles] = useState<File[]>([])
  const [workspace, setWorkspace] = useState<IntegrationSession | null>(null)
  const [principalId, setPrincipalId] = useState('')
  const [sourceConfigs, setSourceConfigs] = useState<Record<string, IntegrationSourceConfig>>({})
  const [sourceSettings, setSourceSettings] = useState<Record<string, SourceSettings>>({})
  const [method, setMethod] = useState<IntegrationMethod>('left')
  const [normalize, setNormalize] = useState(false)
  const [analysis, setAnalysis] = useState<IntegrationAnalysisResponse | null>(null)
  const [result, setResult] = useState<IntegrationResultResponse | null>(null)
  const [action, setAction] = useState<Action>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    const integrationId = workspace?.integration_id
    return () => {
      const accessToken = accessTokenRef.current
      if (integrationId && accessToken) {
        void deleteIntegrationSession(integrationId, accessToken).catch(() => undefined)
      }
    }
  }, [workspace?.integration_id])

  function invalidateOutput() {
    setAnalysis(null)
    setResult(null)
    setNotice('')
  }

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    setFiles(Array.from(event.target.files ?? []))
    setError('')
    setNotice('')
  }

  async function handleUpload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setNotice('')
    if (files.length < 2) {
      setError('Selecciona al menos dos archivos CSV o Excel.')
      return
    }
    if (!session?.access_token) {
      setError('No se encontró una sesión válida. Vuelve a iniciar sesión.')
      return
    }

    setAction('upload')
    try {
      const created = await createIntegrationSession(files, session.access_token)
      const firstSource = created.sources[0]
      setWorkspace(created)
      setPrincipalId(firstSource?.source_id ?? '')
      setSourceConfigs(createSourceConfigs(created.sources, firstSource?.source_id ?? ''))
      setSourceSettings(Object.fromEntries(created.sources.map((source) => [source.source_id, {
        sheet: source.sheet ?? '',
        headerRow: String(source.header_row),
      }])))
      setAnalysis(null)
      setResult(null)
      setNotice(`Se prepararon ${created.sources.length} archivos temporales. Revisa hojas y conectores antes de integrar.`)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudieron leer los archivos seleccionados.')
    } finally {
      setAction(null)
    }
  }

  async function clearWorkspace() {
    const integrationId = workspace?.integration_id
    if (integrationId && session?.access_token) {
      try {
        await deleteIntegrationSession(integrationId, session.access_token)
      } catch {
        // La sesión también vence automáticamente si no se puede borrar ahora.
      }
    }
    if (fileInputRef.current) fileInputRef.current.value = ''
    setFiles([])
    setWorkspace(null)
    setPrincipalId('')
    setSourceConfigs({})
    setSourceSettings({})
    setAnalysis(null)
    setResult(null)
    setError('')
    setNotice('')
  }

  function updateSourceConfig(sourceId: string, next: IntegrationSourceConfig) {
    setSourceConfigs((current) => ({ ...current, [sourceId]: next }))
    invalidateOutput()
  }

  function changePrincipal(nextPrincipalId: string) {
    setPrincipalId(nextPrincipalId)
    if (workspace) setSourceConfigs(createSourceConfigs(workspace.sources, nextPrincipalId))
    invalidateOutput()
  }

  async function applySourceSettings(source: IntegrationSource) {
    if (!workspace || !session?.access_token) return
    const settings = sourceSettings[source.source_id] ?? { sheet: source.sheet ?? '', headerRow: '1' }
    const headerRow = Number.parseInt(settings.headerRow, 10)
    if (!Number.isInteger(headerRow) || headerRow < 1 || headerRow > 50) {
      setError('La fila de encabezado debe ser un número entre 1 y 50.')
      return
    }

    setError('')
    setAction('read')
    try {
      const updatedSource = await readIntegrationSource(
        workspace.integration_id,
        source.source_id,
        session.access_token,
        { sheet: settings.sheet || null, headerRow },
      )
      const updatedSources = workspace.sources.map((item) => item.source_id === updatedSource.source_id ? updatedSource : item)
      setWorkspace({ ...workspace, sources: updatedSources })
      setSourceSettings((current) => ({
        ...current,
        [source.source_id]: { sheet: updatedSource.sheet ?? '', headerRow: String(updatedSource.header_row) },
      }))
      setSourceConfigs(createSourceConfigs(updatedSources, principalId))
      invalidateOutput()
      setNotice(`${source.filename} se volvió a leer con la hoja y encabezado seleccionados.`)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo leer la hoja seleccionada.')
    } finally {
      setAction(null)
    }
  }

  function buildRequest(): IntegrationOperationRequest {
    if (!workspace || !principalId) throw new Error('Selecciona el archivo principal.')
    const sources = workspace.sources.filter((source) => source.source_id !== principalId).map((source) => {
      const config = sourceConfigs[source.source_id]
      if (!config?.connectors.length || !config.columns.length) {
        throw new Error(`Define conectores y al menos una columna para ${source.filename}.`)
      }
      return config
    })
    return { principal_source_id: principalId, method, normalize, sources }
  }

  async function handleDiagnose() {
    if (!workspace || !session?.access_token) return
    setError('')
    setAction('diagnose')
    try {
      const response = await diagnoseIntegration(workspace.integration_id, buildRequest(), session.access_token)
      setAnalysis(response)
      setResult(null)
      setNotice('Diagnóstico calculado con las claves seleccionadas; aún no se ha generado el archivo consolidado.')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo analizar la configuración.')
    } finally {
      setAction(null)
    }
  }

  async function handleExecute() {
    if (!workspace || !session?.access_token) return
    setError('')
    setAction('execute')
    try {
      const response = await executeIntegration(workspace.integration_id, buildRequest(), session.access_token)
      setResult(response)
      setAnalysis(null)
      setNotice(`Integración calculada: ${response.rows.toLocaleString('es-ES')} filas y ${response.columns.length} columnas. La fuente original no se modificó.`)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo integrar las fuentes.')
    } finally {
      setAction(null)
    }
  }

  async function loadResultPage(nextPage: number) {
    if (!workspace || !session?.access_token) return
    setError('')
    setAction('page')
    try {
      setResult(await getIntegrationResultPage(workspace.integration_id, session.access_token, { page: nextPage, pageSize: 100 }))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo cargar la página del resultado.')
    } finally {
      setAction(null)
    }
  }

  async function handleExport(fileFormat: 'csv' | 'xlsx') {
    if (!workspace || !session?.access_token) return
    setError('')
    setAction('export')
    try {
      const blob = await exportIntegrationResult(workspace.integration_id, session.access_token, fileFormat)
      downloadBlob(blob, `integracion_arex.${fileFormat}`)
      setNotice(`Archivo ${fileFormat.toUpperCase()} exportado con todas las filas del resultado.`)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo exportar la integración.')
    } finally {
      setAction(null)
    }
  }

  function updateConnector(
    source: IntegrationSource,
    connectorIndex: number,
    field: keyof IntegrationConnector,
    value: string,
  ) {
    const current = sourceConfigs[source.source_id]
    if (!current) return
    const connectors = current.connectors.map((connector, index) => (
      index === connectorIndex ? { ...connector, [field]: value } : connector
    ))
    updateSourceConfig(source.source_id, { ...current, connectors })
  }

  function addConnector(source: IntegrationSource) {
    const current = sourceConfigs[source.source_id]
    const principal = workspace?.sources.find((item) => item.source_id === principalId)
    if (!current || !principal || current.connectors.length >= 20) return
    const nextLeft = principal.columns.find((column) => !current.connectors.some((item) => item.principal_column === column))
    const nextRight = source.columns.find((column) => !current.connectors.some((item) => item.source_column === column))
    if (!nextLeft || !nextRight) {
      setError('No hay más columnas distintas disponibles para agregar un conector compuesto.')
      return
    }
    updateSourceConfig(source.source_id, {
      ...current,
      connectors: [...current.connectors, { principal_column: nextLeft, source_column: nextRight }],
    })
  }

  function removeConnector(source: IntegrationSource, connectorIndex: number) {
    const current = sourceConfigs[source.source_id]
    if (!current || current.connectors.length <= 1) return
    updateSourceConfig(source.source_id, {
      ...current,
      connectors: current.connectors.filter((_, index) => index !== connectorIndex),
    })
  }

  function toggleOutputColumn(source: IntegrationSource, column: string, selected: boolean) {
    const current = sourceConfigs[source.source_id]
    if (!current) return
    const columns = selected
      ? [...current.columns, column]
      : current.columns.filter((item) => item !== column)
    updateSourceConfig(source.source_id, { ...current, columns })
  }

  const principal = workspace?.sources.find((source) => source.source_id === principalId)
  const secondarySources = workspace?.sources.filter((source) => source.source_id !== principalId) ?? []

  return (
    <section className="integration-page">
      <header className="integration-heading">
        <div>
          <p className="eyebrow">AREX 2.0 · PREPARACIÓN DE DATOS</p>
          <h1>Integración de datos</h1>
          <p>Combina archivos tabulares por conectores, inspecciona coincidencias y descarga el resultado calculado en Python.</p>
        </div>
        <span className="integration-status"><GitMerge size={15} /> Integración temporal</span>
      </header>

      {error && <div className="integration-message integration-message--error" role="alert"><AlertCircle size={16} />{error}</div>}
      {notice && <div className="integration-message integration-message--success" role="status"><CheckCircle2 size={16} />{notice}</div>}

      {!workspace ? (
        <form className="integration-card" onSubmit={handleUpload}>
          <div className="integration-card-heading">
            <div className="integration-icon"><FileSpreadsheet size={19} /></div>
            <div><h2>Fuentes de integración</h2><p>Selecciona al menos dos archivos CSV o Excel; el contenido se procesa temporalmente.</p></div>
          </div>
          <label className={`integration-file-picker${files.length ? ' integration-file-picker--selected' : ''}`}>
            <span className="integration-file-icon"><Upload size={19} /></span>
            <span className="integration-file-copy">
              <strong>{files.length ? `${files.length} archivos seleccionados` : 'Seleccionar archivos CSV o Excel'}</strong>
              <small>{files.length ? files.map((file) => file.name).join(' · ') : 'Admite .csv, .xls, .xlsx y .xlsm; máximo 10 archivos y 50 MB en conjunto.'}</small>
            </span>
            <span className="integration-file-action">Examinar</span>
            <input ref={fileInputRef} type="file" multiple accept=".csv,.xls,.xlsx,.xlsm" disabled={action !== null} onChange={handleFileChange} />
          </label>
          <div className="integration-actions">
            <button className="integration-button" type="submit" disabled={action !== null || files.length < 2}>
              {action === 'upload' ? <LoaderCircle className="integration-spin" size={15} /> : <Upload size={15} />}
              {action === 'upload' ? 'Leyendo fuentes…' : 'Preparar archivos'}
            </button>
          </div>
          <p className="integration-privacy"><ShieldCheck size={14} /> Los archivos se aíslan por usuario, caducan tras 15 minutos y no modifican los originales.</p>
        </form>
      ) : (
        <>
          <section className="integration-card">
            <div className="integration-card-heading">
              <div className="integration-icon"><FileSpreadsheet size={19} /></div>
              <div><h2>Archivos y lectura</h2><p>Revisa la hoja, la fila de encabezado y una pequeña muestra de cada fuente.</p></div>
              <button className="integration-clear-button" type="button" onClick={() => void clearWorkspace()} disabled={action !== null}><RefreshCw size={14} /> Nueva integración</button>
            </div>
            <div className="integration-source-list">
              {workspace.sources.map((source) => {
                const settings = sourceSettings[source.source_id] ?? { sheet: source.sheet ?? '', headerRow: String(source.header_row) }
                return (
                  <details className="integration-source" key={source.source_id}>
                    <summary>
                      <span className="integration-source-title"><FileSpreadsheet size={15} />{source.filename}</span>
                      <span className="integration-source-meta">{source.rows.toLocaleString('es-ES')} filas · {source.columns.length} columnas</span>
                    </summary>
                    <div className="integration-source-settings">
                      {source.sheets.length > 1 && (
                        <label className="integration-field"><span>Hoja</span>
                          <select value={settings.sheet} onChange={(event) => setSourceSettings((current) => ({ ...current, [source.source_id]: { ...settings, sheet: event.target.value } }))}>
                            {source.sheets.map((sheet) => <option key={sheet} value={sheet}>{sheet}</option>)}
                          </select>
                        </label>
                      )}
                      <label className="integration-field integration-field--header"><span>Fila de encabezado</span>
                        <input type="number" min={1} max={50} value={settings.headerRow} onChange={(event) => setSourceSettings((current) => ({ ...current, [source.source_id]: { ...settings, headerRow: event.target.value } }))} />
                      </label>
                      <button className="integration-secondary-button" type="button" onClick={() => void applySourceSettings(source)} disabled={action !== null}>
                        {action === 'read' ? <LoaderCircle className="integration-spin" size={14} /> : <RefreshCw size={14} />} Aplicar lectura
                      </button>
                    </div>
                    <DataTable columns={source.columns} records={source.preview.slice(0, 5)} />
                  </details>
                )
              })}
            </div>
          </section>

          {principal && (
            <section className="integration-card">
              <div className="integration-card-heading">
                <div className="integration-icon"><GitMerge size={19} /></div>
                <div><h2>Configurar uniones</h2><p>Las claves vacías no se consideran coincidencias; normalizar compara texto sin espacios externos ni diferencias de mayúsculas.</p></div>
              </div>
              <div className="integration-global-settings">
                <label className="integration-field"><span>Archivo principal</span>
                  <select value={principalId} onChange={(event) => changePrincipal(event.target.value)}>
                    {workspace.sources.map((source) => <option key={source.source_id} value={source.source_id}>{source.filename}</option>)}
                  </select>
                </label>
                <label className="integration-field"><span>Método de integración</span>
                  <select value={method} onChange={(event) => { setMethod(event.target.value as IntegrationMethod); invalidateOutput() }}>
                    <option value="left">LEFT · conservar el principal</option>
                    <option value="inner">INNER · solo coincidencias</option>
                    <option value="outer">FULL OUTER · conservar todos</option>
                  </select>
                </label>
                <label className="integration-toggle"><input type="checkbox" checked={normalize} onChange={(event) => { setNormalize(event.target.checked); invalidateOutput() }} /><span>Normalizar conectores</span></label>
              </div>

              <div className="integration-secondary-list">
                {secondarySources.map((source) => {
                  const config = sourceConfigs[source.source_id]
                  if (!config) return null
                  return (
                    <article className="integration-secondary" key={source.source_id}>
                      <div className="integration-secondary-heading">
                        <div><h3>{source.filename}</h3><p>{source.rows.toLocaleString('es-ES')} filas · empareja las claves con {principal.filename}</p></div>
                        <span className="integration-secondary-count">Fuente secundaria</span>
                      </div>
                      <div className="integration-connectors">
                        {config.connectors.map((connector, index) => (
                          <div className="integration-connector-row" key={`${source.source_id}-${index}`}>
                            <label className="integration-field"><span>Campo del principal · {index + 1}</span>
                              <select value={connector.principal_column} onChange={(event) => updateConnector(source, index, 'principal_column', event.target.value)}>
                                {principal.columns.map((column) => <option key={column} value={column}>{column}</option>)}
                              </select>
                            </label>
                            <span className="integration-link-symbol" aria-hidden="true">↔</span>
                            <label className="integration-field"><span>Campo de {source.filename}</span>
                              <select value={connector.source_column} onChange={(event) => updateConnector(source, index, 'source_column', event.target.value)}>
                                {source.columns.map((column) => <option key={column} value={column}>{column}</option>)}
                              </select>
                            </label>
                            <button className="integration-icon-button" type="button" title="Quitar conector" aria-label="Quitar conector" onClick={() => removeConnector(source, index)} disabled={config.connectors.length <= 1}><Trash2 size={14} /></button>
                          </div>
                        ))}
                        <button className="integration-add-connector" type="button" onClick={() => addConnector(source)} disabled={config.connectors.length >= 20}><Plus size={14} /> Agregar conector compuesto</button>
                      </div>
                      <div className="integration-output-settings">
                        <fieldset className="integration-columns-fieldset">
                          <legend>Columnas que se incorporarán</legend>
                          <div className="integration-column-options">
                            {source.columns.map((column) => (
                              <label key={column} className="integration-column-option">
                                <input type="checkbox" checked={config.columns.includes(column)} onChange={(event) => toggleOutputColumn(source, column, event.target.checked)} />
                                <span>{column}</span>
                              </label>
                            ))}
                          </div>
                          <small>Los conectores se usan para la unión; selecciónalos también si quieres conservarlos en el resultado.</small>
                        </fieldset>
                        <label className="integration-field"><span>Registros duplicados</span>
                          <select value={config.duplicate_policy} onChange={(event) => updateSourceConfig(source.source_id, { ...config, duplicate_policy: event.target.value as IntegrationDuplicatePolicy })}>
                            <option value="all">Combinar todas las coincidencias</option>
                            <option value="first">Tomar el primer registro</option>
                            <option value="last">Tomar el último registro</option>
                          </select>
                          <small>La revisión manual de filas duplicadas aún no está disponible en la interfaz web.</small>
                        </label>
                      </div>
                    </article>
                  )
                })}
              </div>

              <div className="integration-actions integration-actions--split">
                <button className="integration-secondary-button" type="button" onClick={() => void handleDiagnose()} disabled={action !== null}>
                  {action === 'diagnose' ? <LoaderCircle className="integration-spin" size={15} /> : <GitMerge size={15} />} Diagnosticar coincidencias
                </button>
                <button className="integration-button" type="button" onClick={() => void handleExecute()} disabled={action !== null || secondarySources.some((source) => !sourceConfigs[source.source_id]?.columns.length)}>
                  {action === 'execute' ? <LoaderCircle className="integration-spin" size={15} /> : <CheckCircle2 size={15} />} Ejecutar integración
                </button>
              </div>
            </section>
          )}

          {analysis && (
            <section className="integration-card">
              <div className="integration-card-heading"><div className="integration-icon"><GitMerge size={19} /></div><div><h2>Diagnóstico de conectores</h2><p>Conteos calculados sobre los datos cargados; las filas estimadas para varias uniones son orientativas.</p></div></div>
              <div className="integration-diagnostics">
                {analysis.diagnostics.map((diagnostic: IntegrationDiagnostic) => (
                  <article className="integration-diagnostic" key={diagnostic.source_id}>
                    <div><h3>{diagnostic.archivo}</h3><span>{(diagnostic.porcentaje_coincidencia * 100).toLocaleString('es-ES', { maximumFractionDigits: 1 })}% de coincidencia</span></div>
                    <dl>
                      <div><dt>Coinciden en principal</dt><dd>{diagnostic.coincidencias_principal.toLocaleString('es-ES')}</dd></div>
                      <div><dt>Sin coincidencia</dt><dd>{diagnostic.sin_coincidencia_principal.toLocaleString('es-ES')}</dd></div>
                      <div><dt>Grupos duplicados</dt><dd>{diagnostic.grupos_duplicados.toLocaleString('es-ES')}</dd></div>
                      <div><dt>Celdas conectoras vacías</dt><dd>{diagnostic.celdas_conector_vacias.toLocaleString('es-ES')}</dd></div>
                      <div><dt>Filas estimadas</dt><dd>{diagnostic.filas_estimadas.toLocaleString('es-ES')}</dd></div>
                    </dl>
                    {diagnostic.tipos_incompatibles.length > 0 && <p className="integration-warning">Hay tipos distintos entre algunos conectores. Considera activar la normalización.</p>}
                  </article>
                ))}
              </div>
            </section>
          )}

          {result && (
            <section className="integration-card integration-result-card">
              <div className="integration-result-heading">
                <div><p className="integration-kicker">VISTA PREVIA CONSOLIDADA</p><h2>Resultado de la integración</h2><p>La vista muestra una página de hasta 100 filas; las descargas incluyen el resultado completo.</p></div>
                <div className="integration-result-stats"><span><strong>{result.rows.toLocaleString('es-ES')}</strong>Filas</span><span><strong>{result.columns.length.toLocaleString('es-ES')}</strong>Columnas</span><span><strong>{result.method.toUpperCase()}</strong>Método</span></div>
              </div>
              <DataTable columns={result.columns} records={result.records} />
              <div className="integration-result-footer">
                <span>Página {result.page} de {result.total_pages.toLocaleString('es-ES')}</span>
                <div className="integration-pagination">
                  <button type="button" aria-label="Página anterior" onClick={() => void loadResultPage(result.page - 1)} disabled={action !== null || result.page <= 1}><ChevronLeft size={16} /></button>
                  <button type="button" aria-label="Página siguiente" onClick={() => void loadResultPage(result.page + 1)} disabled={action !== null || result.page >= result.total_pages}><ChevronRight size={16} /></button>
                </div>
                <div className="integration-export-actions">
                  <button type="button" onClick={() => void handleExport('csv')} disabled={action !== null}><Download size={14} /> CSV</button>
                  <button type="button" onClick={() => void handleExport('xlsx')} disabled={action !== null}><Download size={14} /> Excel</button>
                </div>
              </div>
            </section>
          )}
        </>
      )}
    </section>
  )
}