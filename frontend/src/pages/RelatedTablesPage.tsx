import { useEffect, useMemo, useState, type FormEvent } from 'react'
import {
  AlertCircle,
  ChevronLeft,
  ChevronRight,
  Database,
  GitMerge,
  LoaderCircle,
  Network,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
} from 'lucide-react'

import { useAuth } from '../auth/AuthProvider'
import {
  closeRelatedConnection,
  connectRelatedDatabase,
  createManualRelation,
  getRelatedCatalog,
  getRelatedSuggestions,
  getRelatedTableColumns,
  getRelatedTableRows,
  listRelatedConnections,
  navigateRelatedTable,
  previewRelatedJoin,
  refreshRelatedCatalog,
  removeManualRelation,
  type RelatedCatalog,
  type RelatedColumn,
  type RelatedConnection,
  type RelatedJoinPreviewResponse,
  type RelatedRelation,
  type RelatedRowsResponse,
} from '../api/client'
import '../styles/data-lineal.css'
import '../styles/related-tables.css'

const PAGE_SIZE = 25
const DEFAULT_BROWSE_COLUMNS = 50
const MAX_BROWSE_COLUMNS = 100
const DATABASE_MOTORS = [
  { value: 'PostgreSQL', port: '5432', extra: 'Opcional' },
  { value: 'SQL Server', port: '1433', extra: 'Driver ODBC' },
  { value: 'MySQL', port: '3306', extra: 'Opcional' },
  { value: 'Oracle', port: '1521', extra: 'Service name' },
]
const AGGREGATIONS = ['Suma', 'Promedio', 'Mínimo', 'Máximo', 'Conteo']
const TEXT_AGGREGATIONS = ['Mínimo', 'Máximo', 'Conteo']

type ViewName = 'relations' | 'browse' | 'join' | 'map'
type JoinConfig = {
  relationId: string
  targetTable: string
  targetSchema: string
  columns: RelatedColumn[]
  selectedColumns: string[]
  joinType: 'left' | 'inner'
  aggregations: Record<string, string>
}
type RelationLink = {
  relation: RelatedRelation
  targetTable: string
  targetSchema: string
  baseColumns: string[]
  targetColumns: string[]
  oneToMany: boolean
}

function displayValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'object') return JSON.stringify(value) ?? String(value)
  return String(value)
}

function relationLinks(catalog: RelatedCatalog | null, table: string): RelationLink[] {
  if (!catalog || !table) return []
  const links: RelationLink[] = []
  for (const relation of catalog.relations) {
    if (relation.tab_o === table && relation.esq_o === catalog.schema) {
      links.push({
        relation,
        targetTable: relation.tab_d,
        targetSchema: relation.esq_d ?? '',
        baseColumns: relation.cols_o,
        targetColumns: relation.cols_d,
        oneToMany: relation.card === 'N:N',
      })
    }
    if (relation.tab_d === table && relation.esq_d === catalog.schema) {
      links.push({
        relation,
        targetTable: relation.tab_o,
        targetSchema: relation.esq_o ?? '',
        baseColumns: relation.cols_d,
        targetColumns: relation.cols_o,
        oneToMany: relation.card === 'N:1' || relation.card === 'N:N',
      })
    }
  }
  return links
}

function toggleValue(values: string[], value: string): string[] {
  return values.includes(value) ? values.filter((item) => item !== value) : [...values, value]
}

function columnsForRelation(relation: RelatedRelation) {
  return `${relation.tab_o}.${relation.cols_o.join(', ')} → ${relation.tab_d}.${relation.cols_d.join(', ')}`
}

function DataTable({
  columns,
  records,
  emptyText,
  onSelectRow,
}: {
  columns: string[]
  records: Array<Record<string, unknown>>
  emptyText: string
  onSelectRow?: (row: Record<string, unknown>) => void
}) {
  return (
    <div className="related-table-wrap">
      <table className="data-preview-table related-preview-table">
        <thead>
          <tr>
            {onSelectRow && <th>Fila</th>}
            {columns.map((column) => <th key={column}>{column}</th>)}
          </tr>
        </thead>
        <tbody>
          {records.length === 0 ? (
            <tr><td className="data-no-results" colSpan={Math.max(columns.length + (onSelectRow ? 1 : 0), 1)}>{emptyText}</td></tr>
          ) : records.map((row, index) => (
            <tr key={index}>
              {onSelectRow && (
                <td>
                  <button className="related-row-select" type="button" onClick={() => onSelectRow(row)} aria-label={`Seleccionar fila ${index + 1}`}>
                    Seleccionar
                  </button>
                </td>
              )}
              {columns.map((column) => <td key={column} title={displayValue(row[column])}>{displayValue(row[column])}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function RelatedTablesPage() {
  const { session } = useAuth()
  const accessToken = session?.access_token
  const [connections, setConnections] = useState<RelatedConnection[]>([])
  const [connectionId, setConnectionId] = useState('')
  const [catalog, setCatalog] = useState<RelatedCatalog | null>(null)
  const [schema, setSchema] = useState('')
  const [view, setView] = useState<ViewName>('relations')
  const [refreshKey, setRefreshKey] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const [connectionForm, setConnectionForm] = useState({
    motor: 'PostgreSQL', host: '', port: '5432', database: '', username: '', password: '', extra: '',
  })

  const [table, setTable] = useState('')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [tableRows, setTableRows] = useState<RelatedRowsResponse | null>(null)
  const [selectedBrowseColumns, setSelectedBrowseColumns] = useState<string[]>([])
  const [rowsBusy, setRowsBusy] = useState(false)
  const [selectedRow, setSelectedRow] = useState<Record<string, unknown> | null>(null)
  const [relatedRows, setRelatedRows] = useState<{ table: string; filters: Record<string, unknown>; columns: string[]; records: Array<Record<string, unknown>>; limit: number } | null>(null)

  const [manualSource, setManualSource] = useState('')
  const [manualTarget, setManualTarget] = useState('')
  const [sourceColumns, setSourceColumns] = useState<RelatedColumn[]>([])
  const [targetColumns, setTargetColumns] = useState<RelatedColumn[]>([])
  const [keyPairSource, setKeyPairSource] = useState('')
  const [keyPairTarget, setKeyPairTarget] = useState('')
  const [keyPairs, setKeyPairs] = useState<Array<{ source: string; target: string }>>([])
  const [cardinality, setCardinality] = useState('N:1')
  const [relationName, setRelationName] = useState('')
  const [suggestions, setSuggestions] = useState<RelatedRelation[]>([])

  const [baseColumns, setBaseColumns] = useState<RelatedColumn[]>([])
  const [selectedBaseColumns, setSelectedBaseColumns] = useState<string[]>([])
  const [joinConfigs, setJoinConfigs] = useState<JoinConfig[]>([])
  const [joinPreview, setJoinPreview] = useState<RelatedJoinPreviewResponse | null>(null)

  const tables = catalog?.tables ?? []
  const tableNames = tables.map((item) => item.name)
  const currentLinks = useMemo(() => relationLinks(catalog, table), [catalog, table])

  useEffect(() => {
    if (!accessToken) return
    let active = true
    void listRelatedConnections(accessToken)
      .then((items) => {
        if (!active) return
        setConnections(items)
        setConnectionId((current) => current && items.some((item) => item.connection_id === current) ? current : items[0]?.connection_id ?? '')
      })
      .catch((requestError) => {
        if (active) setError(requestError instanceof Error ? requestError.message : 'No se pudieron leer las conexiones.')
      })
    return () => { active = false }
  }, [accessToken])

  useEffect(() => {
    if (!connectionId || !accessToken) {
      setCatalog(null)
      return
    }
    const controller = new AbortController()
    setCatalog(null)
    setBusy(true)
    setError('')
    void getRelatedCatalog(connectionId, accessToken, schema, controller.signal)
      .then((result) => {
        setCatalog(result)
        setTable((current) => result.tables.some((item) => item.name === current) ? current : result.tables[0]?.name ?? '')
        setManualSource((current) => result.tables.some((item) => item.name === current) ? current : result.tables[0]?.name ?? '')
        setManualTarget((current) => result.tables.some((item) => item.name === current) && current !== result.tables[0]?.name ? current : result.tables[1]?.name ?? '')
        setSelectedRow(null)
        setRelatedRows(null)
        setJoinConfigs([])
        setJoinPreview(null)
      })
      .catch((requestError) => {
        if (!controller.signal.aborted) setError(requestError instanceof Error ? requestError.message : 'No se pudo leer el catálogo.')
      })
      .finally(() => { if (!controller.signal.aborted) setBusy(false) })
    return () => controller.abort()
  }, [connectionId, accessToken, schema, refreshKey])

  useEffect(() => {
    if (!connectionId || !table || !accessToken || view !== 'browse' || !selectedBrowseColumns.length) {
      setTableRows(null)
      return
    }
    const controller = new AbortController()
    const timeout = window.setTimeout(() => {
      setRowsBusy(true)
      void getRelatedTableRows(connectionId, accessToken, {
        schema,
        table,
        search,
        page,
        pageSize: PAGE_SIZE,
        columns: selectedBrowseColumns,
      }, controller.signal)
        .then((result) => setTableRows(result))
        .catch((requestError) => {
          if (!controller.signal.aborted) setError(requestError instanceof Error ? requestError.message : 'No se pudieron consultar las filas.')
        })
        .finally(() => { if (!controller.signal.aborted) setRowsBusy(false) })
    }, search ? 250 : 0)
    return () => { window.clearTimeout(timeout); controller.abort() }
  }, [connectionId, accessToken, schema, table, search, page, view, selectedBrowseColumns])

  useEffect(() => {
    if (!connectionId || !table || !accessToken) return
    let active = true
    void getRelatedTableColumns(connectionId, accessToken, table, schema)
      .then((result) => {
        if (!active) return
        setBaseColumns(result)
        setSelectedBaseColumns(result.map((item) => item.Columna))
        setSelectedBrowseColumns(result.slice(0, DEFAULT_BROWSE_COLUMNS).map((item) => item.Columna))
      })
      .catch(() => { if (active) setBaseColumns([]) })
    return () => { active = false }
  }, [connectionId, accessToken, schema, table])

  useEffect(() => {
    if (!connectionId || !accessToken || !manualSource || !manualTarget) return
    let active = true
    void Promise.all([
      getRelatedTableColumns(connectionId, accessToken, manualSource, schema),
      getRelatedTableColumns(connectionId, accessToken, manualTarget, schema),
    ]).then(([source, target]) => {
      if (active) { setSourceColumns(source); setTargetColumns(target) }
    }).catch(() => {
      if (active) { setSourceColumns([]); setTargetColumns([]) }
    })
    return () => { active = false }
  }, [connectionId, accessToken, schema, manualSource, manualTarget])

  function clearFeedback() {
    setError('')
    setNotice('')
  }

  async function handleConnect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    clearFeedback()
    if (!accessToken) return setError('La sesión ha caducado. Vuelve a iniciar sesión.')
    setBusy(true)
    try {
      const connected = await connectRelatedDatabase(accessToken, {
        ...connectionForm,
        port: Number(connectionForm.port),
      })
      const updated = await listRelatedConnections(accessToken)
      setConnections(updated)
      setConnectionId(connected.connection_id)
      setSchema('')
      setConnectionForm((current) => ({ ...current, password: '' }))
      setNotice(`Conexión comprobada: ${connected.label}.`)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo conectar a la base de datos.')
    } finally {
      setBusy(false)
    }
  }

  async function handleRefreshCatalog() {
    if (!connectionId || !accessToken) return
    clearFeedback()
    setBusy(true)
    try {
      const refreshed = await refreshRelatedCatalog(connectionId, accessToken, schema)
      setCatalog(refreshed)
      setNotice('Catálogo y metadatos actualizados.')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo actualizar el catálogo.')
    } finally {
      setBusy(false)
    }
  }

  async function handleCloseConnection() {
    if (!connectionId || !accessToken) return
    clearFeedback()
    try {
      await closeRelatedConnection(connectionId, accessToken)
      const updated = await listRelatedConnections(accessToken)
      setConnections(updated)
      setConnectionId(updated[0]?.connection_id ?? '')
      setSchema('')
      setNotice('Conexión cerrada y liberada del backend.')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo cerrar la conexión.')
    }
  }

  async function handleCreateRelation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    clearFeedback()
    if (!connectionId || !accessToken) return
    if (!keyPairs.length) {
      setError('Añade al menos un par de columnas llave para crear la relación.')
      return
    }
    setBusy(true)
    try {
      await createManualRelation(connectionId, accessToken, {
        schema: schema || null,
        source_table: manualSource,
        source_columns: keyPairs.map((pair) => pair.source),
        target_table: manualTarget,
        target_columns: keyPairs.map((pair) => pair.target),
        cardinality,
        name: relationName,
      })
      setKeyPairs([])
      setKeyPairSource('')
      setKeyPairTarget('')
      setRelationName('')
      setNotice('Relación manual creada para esta conexión temporal.')
      setRefreshKey((current) => current + 1)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo crear la relación.')
    } finally {
      setBusy(false)
    }
  }

  async function handleSuggestions() {
    if (!connectionId || !accessToken) return
    clearFeedback()
    try {
      const result = await getRelatedSuggestions(connectionId, accessToken, schema)
      setSuggestions(result)
      if (!result.length) setNotice('No se encontraron sugerencias nuevas basadas en nombres de llaves primarias.')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudieron analizar las sugerencias.')
    }
  }

  async function acceptSuggestion(suggestion: RelatedRelation) {
    if (!connectionId || !accessToken) return
    clearFeedback()
    try {
      await createManualRelation(connectionId, accessToken, {
        schema: schema || null,
        source_table: suggestion.tab_o,
        source_columns: suggestion.cols_o,
        target_table: suggestion.tab_d,
        target_columns: suggestion.cols_d,
        cardinality: suggestion.card,
        name: suggestion.nombre,
      })
      setSuggestions((current) => current.filter((item) => item.id !== suggestion.id))
      setNotice('Sugerencia aceptada como relación manual temporal.')
      setRefreshKey((current) => current + 1)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo guardar la sugerencia.')
    }
  }

  async function handleDeleteRelation(relation: RelatedRelation) {
    if (!connectionId || !accessToken) return
    clearFeedback()
    try {
      await removeManualRelation(connectionId, accessToken, relation.id, schema)
      setNotice('Relación manual eliminada.')
      setRefreshKey((current) => current + 1)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo eliminar la relación.')
    }
  }

  async function openRelated(link: RelationLink) {
    if (!connectionId || !accessToken || !selectedRow) return
    const filters = Object.fromEntries(link.baseColumns.map((column, index) => [link.targetColumns[index], selectedRow[column]]))
    if (Object.values(filters).some((value) => value === null || value === undefined)) {
      setError('La fila seleccionada contiene una llave vacía y no se puede seguir la relación.')
      return
    }
    clearFeedback()
    try {
      setRelatedRows(await navigateRelatedTable(connectionId, accessToken, {
        schema: link.targetSchema,
        table: link.targetTable,
        filters,
      }))
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo consultar la tabla relacionada.')
    }
  }

  async function addJoin(relationId: string) {
    if (!connectionId || !accessToken || joinConfigs.some((item) => item.relationId === relationId)) return
    const link = relationLinks(catalog, table).find((item) => item.relation.id === relationId)
    if (!link) return
    try {
      const columns = await getRelatedTableColumns(connectionId, accessToken, link.targetTable, link.targetSchema)
      setJoinConfigs((current) => current.length >= 5 ? current : [...current, {
        relationId,
        targetTable: link.targetTable,
        targetSchema: link.targetSchema,
        columns,
        selectedColumns: [],
        joinType: 'left',
        aggregations: {},
      }])
      setJoinPreview(null)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudieron leer las columnas relacionadas.')
    }
  }

  async function handleJoinPreview() {
    if (!connectionId || !accessToken || !table) return
    clearFeedback()
    if (!selectedBaseColumns.length || !joinConfigs.length || joinConfigs.some((item) => !item.selectedColumns.length)) {
      setError('Elige columnas de la tabla base y de cada tabla relacionada.')
      return
    }
    setBusy(true)
    try {
      const preview = await previewRelatedJoin(connectionId, accessToken, {
        schema: schema || null,
        table,
        columns: selectedBaseColumns,
        joins: joinConfigs.map((item) => ({
          relation_id: item.relationId,
          join_type: item.joinType,
          columns: item.selectedColumns,
          aggregations: item.aggregations,
        })),
      })
      setJoinPreview(preview)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo generar la unión.')
    } finally {
      setBusy(false)
    }
  }

  const connected = connections.find((item) => item.connection_id === connectionId)

  return (
    <main className="data-lineal-page related-tables-page">
      <header className="data-page-heading">
        <p className="eyebrow"><Network size={13} /> MODELO RELACIONAL</p>
        <h1>Tablas relacionadas</h1>
        <p>Explora relaciones SQL, navega entre registros y prepara vistas previas de uniones sin alterar las tablas de origen.</p>
      </header>

      <section className="data-upload-card related-connection-card">
        <div className="data-card-heading">
          <span className="data-card-icon"><Database size={18} /></span>
          <div><h2>Conexión de base de datos</h2><p>El backend conserva la conexión solo en memoria mientras se usa.</p></div>
        </div>
        <form className="related-connection-form" onSubmit={handleConnect}>
          <label className="data-option-field">Motor
            <select value={connectionForm.motor} onChange={(event) => {
              const motor = DATABASE_MOTORS.find((item) => item.value === event.target.value)
              setConnectionForm((current) => ({ ...current, motor: event.target.value, port: motor?.port ?? current.port }))
            }}>
              {DATABASE_MOTORS.map((item) => <option key={item.value} value={item.value}>{item.value}</option>)}
            </select>
          </label>
          <label className="data-option-field">Servidor / IP
            <input autoComplete="off" required maxLength={253} value={connectionForm.host} onChange={(event) => setConnectionForm((current) => ({ ...current, host: event.target.value }))} placeholder="db.empresa.com" />
          </label>
          <label className="data-option-field data-option-field--port">Puerto
            <input type="number" min="1" max="65535" required value={connectionForm.port} onChange={(event) => setConnectionForm((current) => ({ ...current, port: event.target.value }))} />
          </label>
          <label className="data-option-field">Base de datos
            <input autoComplete="off" required maxLength={128} value={connectionForm.database} onChange={(event) => setConnectionForm((current) => ({ ...current, database: event.target.value }))} />
          </label>
          <label className="data-option-field">Usuario
            <input autoComplete="username" required maxLength={128} value={connectionForm.username} onChange={(event) => setConnectionForm((current) => ({ ...current, username: event.target.value }))} />
          </label>
          <label className="data-option-field">Contraseña
            <input type="password" autoComplete="new-password" maxLength={512} value={connectionForm.password} onChange={(event) => setConnectionForm((current) => ({ ...current, password: event.target.value }))} />
          </label>
          <label className="data-option-field">{DATABASE_MOTORS.find((item) => item.value === connectionForm.motor)?.extra}
            <input autoComplete="off" maxLength={128} value={connectionForm.extra} onChange={(event) => setConnectionForm((current) => ({ ...current, extra: event.target.value }))} placeholder={connectionForm.motor === 'SQL Server' ? 'ODBC Driver 18 for SQL Server' : 'Opcional'} />
          </label>
          <div className="related-connect-actions">
            <button className="data-submit-button" type="submit" disabled={busy}>
              {busy ? <LoaderCircle className="data-spinner" size={14} /> : <Database size={14} />} Probar y conectar
            </button>
          </div>
        </form>
        <p className="data-privacy-note"><ShieldCheck size={13} /> Credenciales no devueltas al navegador ni guardadas en el almacenamiento web. Host y puerto deben estar autorizados en AREX_DB_ENDPOINT_ALLOWLIST.</p>

        {connections.length > 0 && (
          <div className="related-active-connection">
            <label className="data-option-field">Conexión activa
              <select value={connectionId} onChange={(event) => { setCatalog(null); setSelectedBrowseColumns([]); setConnectionId(event.target.value); setSchema(''); clearFeedback() }}>
                {connections.map((item) => <option key={item.connection_id} value={item.connection_id}>{item.label}</option>)}
              </select>
            </label>
            {catalog && catalog.schemas.length > 0 && (
              <label className="data-option-field">Esquema
                <select value={schema} onChange={(event) => { setSelectedBrowseColumns([]); setSchema(event.target.value); setPage(1); setSearch('') }}>
                  <option value="">(Predeterminado)</option>
                  {catalog.schemas.map((item) => <option key={item} value={item}>{item}</option>)}
                </select>
              </label>
            )}
            <button className="data-clear-button" type="button" onClick={() => void handleRefreshCatalog()} disabled={busy}>
              <RefreshCw size={13} /> Actualizar catálogo
            </button>
            <button className="data-clear-button related-close-button" type="button" onClick={() => void handleCloseConnection()}>
              <Trash2 size={13} /> Cerrar conexión
            </button>
          </div>
        )}
        {connected && <p className="related-session-note">{connected.motor} · sesión temporal de hasta 15 minutos de inactividad</p>}
        {error && <div className="data-error" role="alert"><AlertCircle size={15} />{error}</div>}
        {notice && <p className="editor-result" role="status">{notice}</p>}
      </section>

      {!connectionId ? (
        <section className="data-empty-card">
          <span className="data-empty-icon"><Database size={18} /></span>
          <h2>Conecta una base de datos autorizada</h2>
          <p>La lista de esquemas y relaciones se cargará desde el motor SQL real; no se muestran datos de ejemplo.</p>
        </section>
      ) : busy && !catalog ? (
        <section className="data-empty-card"><LoaderCircle className="data-spinner" size={18} /><p role="status">Leyendo catálogo…</p></section>
      ) : catalog ? (
        <>
          <section className="related-summary-grid" aria-label="Resumen del catálogo">
            <div className="related-summary-card"><span>Tablas y vistas</span><strong>{catalog.table_count.toLocaleString()}</strong></div>
            <div className="related-summary-card"><span>Relaciones declaradas</span><strong>{catalog.declared_count.toLocaleString()}</strong></div>
            <div className="related-summary-card"><span>Relaciones manuales</span><strong>{catalog.manual_count.toLocaleString()}</strong></div>
          </section>

          {catalog.foreign_key_error && <div className="related-warning"><AlertCircle size={14} />{catalog.foreign_key_error} Puedes definir relaciones manualmente.</div>}

          <nav className="related-view-tabs" aria-label="Vistas de tablas relacionadas">
            {[
              ['relations', 'Relaciones'], ['browse', 'Navegar'], ['join', 'Unir tablas'], ['map', 'Mapa'],
            ].map(([value, label]) => (
              <button key={value} type="button" className={view === value ? 'related-view-tab related-view-tab--active' : 'related-view-tab'} onClick={() => setView(value as ViewName)}>
                {value === 'join' ? <GitMerge size={14} /> : value === 'map' ? <Network size={14} /> : <Database size={14} />}{label}
              </button>
            ))}
          </nav>

          {view === 'relations' && (
            <section className="data-preview-card">
              <div className="data-preview-heading related-section-heading">
                <div><span className="section-kicker">CATÁLOGO RELACIONAL</span><h2>Relaciones del esquema</h2></div>
                <button className="data-clear-button" type="button" onClick={() => void handleSuggestions()}><Search size={13} /> Buscar sugerencias</button>
              </div>
              <div className="related-relations-list">
                {catalog.relations.length === 0 ? <p className="related-empty-copy">No hay llaves foráneas declaradas. Puedes crear una relación manual o analizar sugerencias.</p> : catalog.relations.map((relation) => (
                  <article className="related-relation-card" key={relation.id}>
                    <div className="related-relation-copy">
                      <strong>{relation.nombre || `${relation.tab_o} → ${relation.tab_d}`}</strong>
                      <span>{columnsForRelation(relation)}</span>
                      <small>{relation.origen} · {relation.card}</small>
                    </div>
                    {relation.origen === 'manual' && (
                      <button className="related-icon-button" type="button" onClick={() => void handleDeleteRelation(relation)} aria-label="Eliminar relación manual" title="Eliminar relación manual"><Trash2 size={14} /></button>
                    )}
                  </article>
                ))}
              </div>

              {suggestions.length > 0 && (
                <div className="related-suggestions">
                  <h3>Sugerencias por nombre de clave</h3>
                  <p>Propuestas basadas en nombres de columnas y llaves primarias; revísalas antes de aceptar.</p>
                  {suggestions.map((item) => (
                    <article className="related-relation-card" key={item.id}>
                      <div className="related-relation-copy"><strong>{item.tab_o} → {item.tab_d}</strong><span>{columnsForRelation(item)}</span><small>Sugerida · {item.card}</small></div>
                      <button className="data-submit-button" type="button" onClick={() => void acceptSuggestion(item)}>Guardar</button>
                    </article>
                  ))}
                </div>
              )}

              <div className="related-manual-box">
                <h3>Crear relación manual</h3>
                <p>Útil cuando la base no declara claves foráneas. Las relaciones manuales duran mientras esta conexión temporal esté activa.</p>
                <form onSubmit={(event) => void handleCreateRelation(event)}>
                  <label className="data-option-field">Tabla origen
                    <select value={manualSource} onChange={(event) => {
                      const nextSource = event.target.value
                      setManualSource(nextSource)
                      if (manualTarget === nextSource) setManualTarget(tableNames.find((name) => name !== nextSource) ?? '')
                      setKeyPairs([])
                      setKeyPairSource('')
                      setKeyPairTarget('')
                    }}>{tableNames.map((name) => <option key={name}>{name}</option>)}</select>
                  </label>
                  <label className="data-option-field">Columna origen
                    <select value={keyPairSource} onChange={(event) => setKeyPairSource(event.target.value)}><option value="">Seleccionar…</option>{sourceColumns.filter((item) => !keyPairs.some((pair) => pair.source === item.Columna)).map((item) => <option key={item.Columna} value={item.Columna}>{item.Columna} · {item['Tipo de dato']}</option>)}</select>
                  </label>
                  <label className="data-option-field">Tabla destino
                    <select value={manualTarget} onChange={(event) => { setManualTarget(event.target.value); setKeyPairs([]); setKeyPairSource(''); setKeyPairTarget('') }}>{tableNames.filter((name) => name !== manualSource).map((name) => <option key={name}>{name}</option>)}</select>
                  </label>
                  <label className="data-option-field">Columna destino
                    <select value={keyPairTarget} onChange={(event) => setKeyPairTarget(event.target.value)}><option value="">Seleccionar…</option>{targetColumns.filter((item) => !keyPairs.some((pair) => pair.target === item.Columna)).map((item) => <option key={item.Columna} value={item.Columna}>{item.Columna} · {item['Tipo de dato']}</option>)}</select>
                  </label>
                  <label className="data-option-field">Cardinalidad
                    <select value={cardinality} onChange={(event) => setCardinality(event.target.value)}><option value="N:1">N:1 · Muchos a uno</option><option value="1:1">1:1 · Uno a uno</option><option value="N:N">N:N · Muchos a muchos</option></select>
                  </label>
                  <label className="data-option-field">Nombre opcional
                    <input maxLength={128} value={relationName} onChange={(event) => setRelationName(event.target.value)} placeholder="p. ej. producto_movimiento" />
                  </label>
                  <div className="related-key-pair-actions">
                    <button className="data-clear-button" type="button" disabled={!keyPairSource || !keyPairTarget || keyPairs.length >= 8} onClick={() => { setKeyPairs((current) => [...current, { source: keyPairSource, target: keyPairTarget }]); setKeyPairSource(''); setKeyPairTarget('') }}><Plus size={13} /> Añadir par de llaves</button>
                    <button className="data-submit-button" type="submit" disabled={busy || !manualSource || !manualTarget || !keyPairs.length}><Plus size={14} /> Crear relación</button>
                  </div>
                  {keyPairs.length > 0 && <ul className="related-key-pairs">{keyPairs.map((pair) => <li key={`${pair.source}:${pair.target}`}><span>{pair.source} = {pair.target}</span><button type="button" onClick={() => setKeyPairs((current) => current.filter((item) => item !== pair))} aria-label={`Quitar par ${pair.source} y ${pair.target}`}><Trash2 size={12} /></button></li>)}</ul>}
                </form>
              </div>
            </section>
          )}

          {view === 'browse' && (
            <section className="data-preview-card">
              <div className="data-preview-heading related-section-heading">
                <div><span className="section-kicker">EXPLORACIÓN DE SOLO LECTURA</span><h2>Registros de tablas</h2></div>
                <label className="data-option-field related-table-select">Tabla
                  <select value={table} onChange={(event) => { setTable(event.target.value); setSelectedBrowseColumns([]); setPage(1); setSelectedRow(null); setRelatedRows(null); setJoinConfigs([]); setJoinPreview(null) }}>{tableNames.map((name) => <option key={name}>{name}</option>)}</select>
                </label>
              </div>
              <div className="data-table-toolbar">
                <label className="data-search-field"><Search size={14} /><input value={search} onChange={(event) => { setSearch(event.target.value); setPage(1); setSelectedRow(null); setRelatedRows(null) }} placeholder="Buscar en la tabla…" /></label>
                <span className="data-table-status">{rowsBusy ? 'Consultando…' : `${(tableRows?.total_rows ?? 0).toLocaleString()} filas`}</span>
              </div>
              <details className="related-columns-control">
                <summary>Columnas visibles: {selectedBrowseColumns.length} de {baseColumns.length} (máximo {MAX_BROWSE_COLUMNS})</summary>
                <div className="related-checkbox-grid">
                  {baseColumns.map((column) => {
                    const selected = selectedBrowseColumns.includes(column.Columna)
                    return (
                      <label key={column.Columna}>
                        <input
                          type="checkbox"
                          checked={selected}
                          disabled={selected ? selectedBrowseColumns.length === 1 : selectedBrowseColumns.length >= MAX_BROWSE_COLUMNS}
                          onChange={() => {
                            setSelectedBrowseColumns((current) => toggleValue(current, column.Columna))
                            setPage(1)
                            setSelectedRow(null)
                            setRelatedRows(null)
                          }}
                        />
                        {column.Columna}<small>{column['Tipo de dato']}</small>
                      </label>
                    )
                  })}
                </div>
              </details>
              {tableRows && <DataTable columns={tableRows.columns} records={tableRows.records} emptyText="No hay filas que coincidan con la búsqueda." onSelectRow={setSelectedRow} />}
              <div className="data-table-pagination">
                <span>Página {tableRows?.page ?? page} de {Math.max(tableRows?.total_pages ?? 1, 1)}</span>
                <div className="data-pagination-controls">
                  <button type="button" onClick={() => setPage((current) => Math.max(1, current - 1))} disabled={page <= 1 || rowsBusy} aria-label="Página anterior"><ChevronLeft size={15} /></button>
                  <button type="button" onClick={() => setPage((current) => current + 1)} disabled={rowsBusy || page >= (tableRows?.total_pages ?? 1)} aria-label="Página siguiente"><ChevronRight size={15} /></button>
                </div>
              </div>
              {currentLinks.length > 0 && (
                <div className="related-navigation-box">
                  <h3>{selectedRow ? 'Navegar desde la fila seleccionada' : 'Selecciona una fila para abrir sus tablas relacionadas'}</h3>
                  {selectedRow && currentLinks.map((link) => (
                    <button className="related-link-button" key={link.relation.id} type="button" onClick={() => void openRelated(link)}>
                      Abrir {link.targetTable} <span>({link.baseColumns.map((column) => `${column}=${displayValue(selectedRow[column])}`).join(', ')})</span>
                    </button>
                  ))}
                </div>
              )}
              {relatedRows && (
                <div className="related-child-results">
                  <div className="data-preview-heading"><div><span className="section-kicker">RESULTADO RELACIONADO</span><h2>{relatedRows.table}</h2><p>Filtrado por {Object.entries(relatedRows.filters).map(([key, value]) => `${key}=${displayValue(value)}`).join(', ')}</p></div></div>
                  <DataTable columns={relatedRows.columns} records={relatedRows.records} emptyText="No se encontraron registros relacionados." />
                  {relatedRows.records.length === relatedRows.limit && <p className="data-preview-footnote">La navegación está limitada a {relatedRows.limit} filas.</p>}
                </div>
              )}
            </section>
          )}

          {view === 'join' && (
            <section className="data-preview-card">
              <div className="data-preview-heading related-section-heading">
                <div><span className="section-kicker">CONSULTA SQL CONSTRUIDA</span><h2>Vista previa de unión</h2></div>
                <label className="data-option-field related-table-select">Tabla base
                  <select value={table} onChange={(event) => { setTable(event.target.value); setJoinConfigs([]); setJoinPreview(null) }}>{tableNames.map((name) => <option key={name}>{name}</option>)}</select>
                </label>
              </div>
              <p className="related-explainer">Selecciona solo las columnas que necesitas. La vista previa devuelve hasta 200 filas; el motor heredado limita la ejecución completa a 50.000.</p>
              <div className="related-column-picker">
                <h3>Columnas de {table}</h3>
                <div className="related-checkbox-grid">{baseColumns.map((column) => (
                  <label key={column.Columna}><input type="checkbox" checked={selectedBaseColumns.includes(column.Columna)} onChange={() => { setSelectedBaseColumns((current) => toggleValue(current, column.Columna)); setJoinPreview(null) }} />{column.Columna}<small>{column['Tipo de dato']}</small></label>
                ))}</div>
              </div>
              <div className="related-add-join">
                <label className="data-option-field">Tabla relacionada
                  <select value="" onChange={(event) => { if (event.target.value) void addJoin(event.target.value) }}>
                    <option value="">Añadir una relación…</option>
                    {currentLinks.filter((link) => !joinConfigs.some((item) => item.relationId === link.relation.id)).map((link) => <option key={link.relation.id} value={link.relation.id}>{link.targetTable} · {link.relation.card}</option>)}
                  </select>
                </label>
              </div>
              {joinConfigs.map((config) => {
                const link = currentLinks.find((item) => item.relation.id === config.relationId)
                return (
                  <article className="related-join-card" key={config.relationId}>
                    <div className="related-join-heading"><div><h3>{config.targetTable}</h3><p>{link ? columnsForRelation(link.relation) : ''}</p></div><button className="related-icon-button" type="button" onClick={() => { setJoinConfigs((current) => current.filter((item) => item.relationId !== config.relationId)); setJoinPreview(null) }} aria-label="Quitar tabla de la unión"><Trash2 size={14} /></button></div>
                    <label className="data-option-field">Tipo de unión
                      <select value={config.joinType} onChange={(event) => { setJoinConfigs((current) => current.map((item) => item.relationId === config.relationId ? { ...item, joinType: event.target.value as 'left' | 'inner' } : item)); setJoinPreview(null) }}><option value="left">LEFT JOIN · conserva filas base</option><option value="inner">INNER JOIN · solo coincidencias</option></select>
                    </label>
                    {link?.oneToMany && <div className="related-warning"><AlertCircle size={14} />La relación puede repetir filas base. Usa agregación si necesitas una fila por registro.</div>}
                    <div className="related-checkbox-grid">{config.columns.map((column) => {
                      const numeric = /int|numeric|decimal|float|double|real|number|money/i.test(column['Tipo de dato'])
                      const choices = numeric ? AGGREGATIONS : TEXT_AGGREGATIONS
                      return (
                        <div className="related-join-column" key={column.Columna}>
                          <label><input type="checkbox" checked={config.selectedColumns.includes(column.Columna)} onChange={() => { setJoinConfigs((current) => current.map((item) => item.relationId === config.relationId ? { ...item, selectedColumns: toggleValue(item.selectedColumns, column.Columna), aggregations: Object.fromEntries(Object.entries(item.aggregations).filter(([name]) => name !== column.Columna)) } : item)); setJoinPreview(null) }} />{column.Columna}<small>{column['Tipo de dato']}</small></label>
                          {link?.oneToMany && config.selectedColumns.includes(column.Columna) && (
                            <select aria-label={`Agregación para ${column.Columna}`} value={config.aggregations[column.Columna] ?? ''} onChange={(event) => { setJoinConfigs((current) => current.map((item) => {
                              if (item.relationId !== config.relationId) return item
                              const aggregations = { ...item.aggregations }
                              if (event.target.value) aggregations[column.Columna] = event.target.value
                              else delete aggregations[column.Columna]
                              return { ...item, aggregations }
                            })); setJoinPreview(null) }}>
                              <option value="">Sin agregar</option>{choices.map((choice) => <option key={choice}>{choice}</option>)}
                            </select>
                          )}
                        </div>
                      )
                    })}</div>
                  </article>
                )
              })}
              <button className="data-submit-button related-preview-action" type="button" disabled={busy || !joinConfigs.length} onClick={() => void handleJoinPreview()}>
                {busy ? <LoaderCircle className="data-spinner" size={14} /> : <GitMerge size={14} />} Generar vista previa
              </button>
              {joinPreview && (
                <div className="related-join-result">
                  <div className="related-summary-grid"><div className="related-summary-card"><span>Filas de base</span><strong>{joinPreview.base_rows.toLocaleString()}</strong></div><div className="related-summary-card"><span>Filas unidas</span><strong>{joinPreview.total_rows.toLocaleString()}</strong></div><div className="related-summary-card"><span>Vista previa</span><strong>{joinPreview.records.length.toLocaleString()}</strong></div></div>
                  {joinPreview.total_rows > joinPreview.base_rows && <div className="related-warning"><AlertCircle size={14} />El resultado multiplica filas de la tabla base; revisa las agregaciones de las relaciones uno a muchos.</div>}
                  {joinPreview.total_rows > joinPreview.row_limit && <div className="related-warning">La unión supera el máximo de {joinPreview.row_limit.toLocaleString()} filas del motor AREX.</div>}
                  <DataTable columns={joinPreview.columns} records={joinPreview.records} emptyText="La unión no devolvió filas." />
                  <details className="related-sql-details"><summary>Ver consulta generada</summary><pre>{joinPreview.sql}</pre></details>
                  <p className="data-preview-footnote">Esta etapa permite revisar la unión. Publicarla como fuente para Datos lineal y Dashboard requiere completar la persistencia/transferencia de fuentes SQL.</p>
                </div>
              )}
            </section>
          )}

          {view === 'map' && (
            <section className="data-preview-card">
              <div className="data-preview-heading"><div><span className="section-kicker">MAPA DEL ESQUEMA</span><h2>Tablas y relaciones</h2><p>Representación textual basada en las relaciones detectadas y guardadas para esta sesión.</p></div></div>
              {catalog.relations.length === 0 ? <p className="related-empty-copy">No hay relaciones disponibles para dibujar en este esquema.</p> : (
                <div className="related-map-list">
                  {[...new Set(catalog.relations.flatMap((item) => [item.tab_o, item.tab_d]))].map((name) => <span className="related-map-node" key={name}>{name}</span>)}
                  <div className="related-map-edges">
                    {catalog.relations.map((relation) => <article className="related-map-edge" key={relation.id}><strong>{relation.tab_o}</strong><span aria-hidden="true">→</span><strong>{relation.tab_d}</strong><small>{relation.cols_o.join(', ')} = {relation.cols_d.join(', ')} · {relation.card} · {relation.origen}</small></article>)}
                  </div>
                </div>
              )}
            </section>
          )}
        </>
      ) : null}
    </main>
  )
}