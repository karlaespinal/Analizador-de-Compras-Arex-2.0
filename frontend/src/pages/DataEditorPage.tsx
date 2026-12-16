import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Download,
  FileSpreadsheet,
  LoaderCircle,
  RotateCcw,
  Search,
  ShieldCheck,
  Upload,
} from 'lucide-react'

import {
  applyDataEditorOperation,
  deleteDataDataset,
  exportDataDataset,
  getDataEditorState,
  resetDataEditor,
  undoDataEditorOperation,
  uploadDataPreview,
  type DataEditOperation,
  type DataEditorResponse,
  type DataPreviewResponse,
} from '../api/client'
import { useAuth } from '../auth/AuthProvider'
import '../styles/data-lineal.css'
import '../styles/data-editor.css'

const PAGE_SIZE = 25

const operations: Array<{ value: DataEditOperation; label: string; detail: string }> = [
  { value: 'separar_por_delimitador', label: 'Separar por delimitador', detail: 'Divide una columna en varias.' },
  { value: 'convertir_tipo', label: 'Convertir tipo de dato', detail: 'Convierte texto, números o fechas.' },
  { value: 'concatenar_columnas', label: 'Concatenar columnas', detail: 'Combina valores de varias columnas.' },
  { value: 'eliminar_duplicados', label: 'Eliminar duplicados', detail: 'Conserva las apariciones indicadas.' },
  { value: 'limpiar_espacios', label: 'Limpiar espacios', detail: 'Quita espacios iniciales y repetidos.' },
  { value: 'eliminar_filas_vacias', label: 'Eliminar filas vacías', detail: 'Retira las filas sin valores.' },
  { value: 'eliminar_columnas_vacias', label: 'Eliminar columnas vacías', detail: 'Retira las columnas sin valores.' },
  { value: 'reemplazar_valores', label: 'Reemplazar valores', detail: 'Sustituye valores en columnas elegidas.' },
  { value: 'eliminar_columnas', label: 'Eliminar columnas', detail: 'Quita columnas seleccionadas.' },
  { value: 'renombrar_columna', label: 'Renombrar columna', detail: 'Cambia el nombre de una columna.' },
  { value: 'gestionar_nulos', label: 'Gestionar valores nulos', detail: 'Elimina o rellena valores ausentes.' },
]

function displayValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'object') return JSON.stringify(value) ?? String(value)
  return String(value)
}

export default function DataEditorPage() {
  const { session } = useAuth()
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const accessTokenRef = useRef(session?.access_token)
  accessTokenRef.current = session?.access_token
  const [file, setFile] = useState<File | null>(null)
  const [sheet, setSheet] = useState('')
  const [headerRow, setHeaderRow] = useState(1)
  const [source, setSource] = useState<DataPreviewResponse | null>(null)
  const [editor, setEditor] = useState<DataEditorResponse | null>(null)
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [operation, setOperation] = useState<DataEditOperation>('renombrar_columna')
  const [parameters, setParameters] = useState<Record<string, unknown>>({})
  const [uploadBusy, setUploadBusy] = useState(false)
  const [editorBusy, setEditorBusy] = useState(false)
  const [tableBusy, setTableBusy] = useState(false)
  const [exportBusy, setExportBusy] = useState(false)
  const [error, setError] = useState('')
  const [tableError, setTableError] = useState('')

  useEffect(() => {
    const datasetId = source?.dataset_id
    const accessToken = session?.access_token
    if (!datasetId || !accessToken) return

    const controller = new AbortController()
    const timeout = window.setTimeout(() => {
      setTableBusy(true)
      setTableError('')
      void getDataEditorState(datasetId, accessToken, { search, page, pageSize: PAGE_SIZE }, controller.signal)
        .then((result) => setEditor(result))
        .catch((requestError) => {
          if (!controller.signal.aborted) {
            setTableError(requestError instanceof Error ? requestError.message : 'No se pudo consultar la copia de trabajo.')
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) setTableBusy(false)
        })
    }, search ? 250 : 0)

    return () => {
      window.clearTimeout(timeout)
      controller.abort()
    }
  }, [source?.dataset_id, session?.access_token, search, page])

  useEffect(() => {
    const datasetId = source?.dataset_id
    return () => {
      const accessToken = accessTokenRef.current
      if (datasetId && accessToken) void deleteDataDataset(datasetId, accessToken).catch(() => undefined)
    }
  }, [source?.dataset_id])

  const columns = editor?.columns ?? source?.columns ?? []

  function setParameter(key: string, value: unknown) {
    setParameters((current) => ({ ...current, [key]: value }))
  }

  function getText(key: string, fallback = ''): string {
    const value = parameters[key]
    return typeof value === 'string' ? value : fallback
  }

  function getBoolean(key: string, fallback = false): boolean {
    const value = parameters[key]
    return typeof value === 'boolean' ? value : fallback
  }

  function getColumns(key: string): string[] {
    const value = parameters[key]
    return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
  }

  function columnField(label: string, key: string, required = true): ReactNode {
    return (
      <label className="editor-field">
        <span>{label}</span>
        <select
          value={getText(key, columns[0] ?? '')}
          onChange={(event) => setParameter(key, event.target.value)}
          required={required}
          disabled={!columns.length}
        >
          {columns.map((column, index) => <option value={column} key={`${column}-${index}`}>{column}</option>)}
        </select>
      </label>
    )
  }

  function multiColumnField(label: string, key = 'columnas', required = false): ReactNode {
    return (
      <label className="editor-field editor-field--wide">
        <span>{label}</span>
        <select
          multiple
          value={getColumns(key)}
          onChange={(event) => setParameter(key, Array.from(event.target.selectedOptions, (option) => option.value))}
          required={required}
          disabled={!columns.length}
          size={Math.min(4, Math.max(2, columns.length))}
        >
          {columns.map((column, index) => <option value={column} key={`${column}-${index}`}>{column}</option>)}
        </select>
        <small>Usa Ctrl o Cmd para seleccionar varias columnas.</small>
      </label>
    )
  }

  function textField(label: string, key: string, placeholder = '', required = false): ReactNode {
    return (
      <label className="editor-field">
        <span>{label}</span>
        <input
          value={getText(key)}
          onChange={(event) => setParameter(key, event.target.value)}
          placeholder={placeholder}
          required={required}
        />
      </label>
    )
  }

  function selectField(label: string, key: string, choices: Array<{ value: string; label: string }>): ReactNode {
    return (
      <label className="editor-field">
        <span>{label}</span>
        <select value={getText(key, choices[0]?.value ?? '')} onChange={(event) => setParameter(key, event.target.value)}>
          {choices.map((choice) => <option value={choice.value} key={choice.value}>{choice.label}</option>)}
        </select>
      </label>
    )
  }

  function checkboxField(label: string, key: string, fallback = false): ReactNode {
    return (
      <label className="editor-checkbox">
        <input type="checkbox" checked={getBoolean(key, fallback)} onChange={(event) => setParameter(key, event.target.checked)} />
        <span>{label}</span>
      </label>
    )
  }

  function operationFields(): ReactNode {
    switch (operation) {
      case 'separar_por_delimitador':
        return <>
          {columnField('Columna de origen', 'columna')}
          {textField('Delimitador', 'delimitador', '-', true)}
          <label className="editor-field">
            <span>Máximo de divisiones (0 = sin límite)</span>
            <input type="number" min="0" max="100" value={String(parameters.max_divisiones ?? 0)} onChange={(event) => setParameter('max_divisiones', Number(event.target.value))} />
          </label>
          {textField('Nombres de columnas, separados por coma', 'nombres_texto', 'Código, fabricante')}
          {checkboxField('Conservar la columna original', 'conservar_original', true)}
          {checkboxField('Tratar las partes vacías como nulas', 'vacios_como_nulos')}
          {!getBoolean('conservar_original', true) && checkboxField('Confirmo eliminar la columna original', 'confirmar')}
        </>
      case 'convertir_tipo':
        return <>
          {columnField('Columna', 'columna')}
          {selectField('Tipo destino', 'tipo_destino', [
            { value: 'Texto', label: 'Texto' }, { value: 'Número entero', label: 'Número entero' },
            { value: 'Número decimal', label: 'Número decimal' }, { value: 'Fecha', label: 'Fecha' },
            { value: 'Fecha y hora', label: 'Fecha y hora' }, { value: 'Detección automática', label: 'Detección automática' },
          ])}
          {textField('Formato de fecha (opcional)', 'formato_fecha', '%d/%m/%Y')}
          {selectField('Separador decimal', 'separador_decimal', [{ value: '.', label: 'Punto' }, { value: ',', label: 'Coma' }])}
          {selectField('Separador de miles', 'separador_miles', [
            { value: ',', label: 'Coma' }, { value: '.', label: 'Punto' }, { value: ' ', label: 'Espacio' },
            { value: "'", label: 'Apóstrofo' }, { value: '__none__', label: 'Ninguno' },
          ])}
        </>
      case 'concatenar_columnas':
        return <>
          {multiColumnField('Columnas a concatenar', 'columnas', true)}
          {textField('Nombre de la nueva columna', 'nombre_nueva', 'Nombre completo', true)}
          {textField('Separador', 'separador', ' ')}
          {checkboxField('Omitir valores vacíos', 'omitir_vacios', true)}
          {checkboxField('Sobrescribir si ya existe', 'sobrescribir')}
          {getBoolean('sobrescribir') && checkboxField('Confirmo sobrescribir la columna existente', 'confirmar')}
        </>
      case 'eliminar_duplicados':
        return <>
          {multiColumnField('Columnas clave (vacío = todas)', 'columnas')}
          {selectField('Tratamiento', 'conservar', [
            { value: 'first', label: 'Conservar primera aparición' },
            { value: 'last', label: 'Conservar última aparición' },
            { value: 'none', label: 'Eliminar todas las repeticiones' },
          ])}
          {checkboxField('Confirmo eliminar las filas duplicadas', 'confirmar')}
        </>
      case 'limpiar_espacios':
        return <>
          {multiColumnField('Columnas de texto (vacío = todas)', 'columnas')}
          {checkboxField('Normalizar espacios repetidos', 'normalizar_repetidos', true)}
        </>
      case 'eliminar_filas_vacias':
        return <>{checkboxField('Confirmo eliminar las filas vacías', 'confirmar')}</>
      case 'eliminar_columnas_vacias':
        return <>{checkboxField('Confirmo eliminar las columnas vacías', 'confirmar')}</>
      case 'reemplazar_valores':
        return <>
          {multiColumnField('Columnas', 'columnas', true)}
          {textField('Valor que se reemplazará', 'valor_anterior', '', true)}
          {textField('Valor nuevo', 'valor_nuevo', '', true)}
        </>
      case 'eliminar_columnas':
        return <>
          {multiColumnField('Columnas a eliminar', 'columnas', true)}
          {checkboxField('Confirmo eliminar las columnas seleccionadas', 'confirmar')}
        </>
      case 'renombrar_columna':
        return <>
          {columnField('Columna', 'columna')}
          {textField('Nuevo nombre', 'nuevo_nombre', 'Nuevo nombre', true)}
          {checkboxField('Reemplazar una columna existente con ese nombre', 'sobrescribir')}
          {getBoolean('sobrescribir') && checkboxField('Confirmo reemplazar la columna existente', 'confirmar')}
        </>
      case 'gestionar_nulos': {
        const strategy = getText('estrategia', 'eliminar_filas')
        return <>
          {multiColumnField('Columnas', 'columnas', true)}
          {selectField('Acción', 'estrategia', [
            { value: 'eliminar_filas', label: 'Eliminar filas con nulos' },
            { value: 'rellenar', label: 'Rellenar con un valor' },
            { value: 'adelante', label: 'Rellenar hacia adelante' },
            { value: 'atras', label: 'Rellenar hacia atrás' },
          ])}
          {strategy === 'rellenar' && textField('Valor de relleno', 'valor_relleno', '', true)}
          {strategy === 'eliminar_filas' && checkboxField('Confirmo eliminar las filas que contengan nulos', 'confirmar')}
        </>
      }
    }
  }

  async function handleUpload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    if (!file) {
      setError('Selecciona un archivo CSV o Excel para continuar.')
      return
    }
    if (!session?.access_token) {
      setError('No se encontró una sesión válida. Vuelve a iniciar sesión.')
      return
    }

    setUploadBusy(true)
    try {
      const result = await uploadDataPreview(file, session.access_token, { sheet, headerRow })
      setSource(result)
      setEditor(null)
      setSheet(result.selected_sheet ?? '')
      setHeaderRow(result.header_row)
      setSearch('')
      setPage(1)
      setParameters({})
      setTableError('')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo preparar el archivo.')
    } finally {
      setUploadBusy(false)
    }
  }

  function clearFile() {
    if (fileInputRef.current) fileInputRef.current.value = ''
    setFile(null)
    setSource(null)
    setEditor(null)
    setSheet('')
    setHeaderRow(1)
    setSearch('')
    setPage(1)
    setError('')
  }

  async function handleOperation(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!source || !editor || !session?.access_token) return
    setEditorBusy(true)
    setError('')
    const payload = { ...parameters }
    if (['separar_por_delimitador', 'convertir_tipo', 'renombrar_columna'].includes(operation)) {
      payload.columna ??= columns[0] ?? ''
    }
    if (operation === 'separar_por_delimitador') {
      const names = getText('nombres_texto').split(',').map((name) => name.trim()).filter(Boolean)
      payload.nombres = names.length ? names : null
    }
    if (operation === 'eliminar_duplicados' && getText('conservar', 'first') === 'none') payload.conservar = false
    if (operation === 'convertir_tipo' && getText('separador_miles', ',') === '__none__') payload.separador_miles = null
    delete payload.nombres_texto

    try {
      const result = await applyDataEditorOperation(
        source.dataset_id,
        session.access_token,
        operation,
        payload,
        editor.version,
      )
      setEditor(result)
      setParameters({})
      setSearch('')
      setPage(1)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo aplicar la transformación.')
    } finally {
      setEditorBusy(false)
    }
  }

  async function handleUndo() {
    if (!source || !editor || !session?.access_token) return
    setEditorBusy(true)
    setError('')
    try {
      setEditor(await undoDataEditorOperation(source.dataset_id, session.access_token, editor.version))
      setSearch('')
      setPage(1)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo deshacer la operación.')
    } finally {
      setEditorBusy(false)
    }
  }

  async function handleReset() {
    if (!source || !editor || !session?.access_token) return
    if (!window.confirm('¿Descartar todos los cambios y restaurar la copia desde el archivo original?')) return
    setEditorBusy(true)
    setError('')
    try {
      setEditor(await resetDataEditor(source.dataset_id, session.access_token, editor.version))
      setSearch('')
      setPage(1)
      setParameters({})
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo restaurar el archivo original.')
    } finally {
      setEditorBusy(false)
    }
  }

  async function handleExport() {
    if (!source || !session?.access_token) return
    setExportBusy(true)
    setError('')
    try {
      const blob = await exportDataDataset(source.dataset_id, session.access_token, '')
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = 'datos_editados.csv'
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 0)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo exportar la copia editada.')
    } finally {
      setExportBusy(false)
    }
  }

  return (
    <div className="data-lineal-page data-editor-page">
      <div className="data-page-heading">
        <p className="eyebrow"><FileSpreadsheet size={13} /> PREPARACIÓN DE FUENTES</p>
        <h1>Edición de datos</h1>
        <p>Prepara una copia temporal para análisis. Las transformaciones usan el motor Python existente y no modifican tu archivo de origen.</p>
      </div>

      <section className="data-upload-card">
        <div className="data-card-heading">
          <div className="data-card-icon"><Upload size={18} /></div>
          <div><h2>Archivo de trabajo</h2><p>Carga CSV o Excel para comenzar una sesión privada y temporal.</p></div>
        </div>
        <form onSubmit={handleUpload}>
          <label className={`data-file-picker${file ? ' data-file-picker--selected' : ''}`}>
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,.xlsx,.xlsm,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
              onChange={(event) => setFile(event.target.files?.[0] ?? null)}
            />
            <span className="data-file-picker-icon"><FileSpreadsheet size={18} /></span>
            <span className="data-file-picker-copy"><strong>{file?.name ?? 'Selecciona un archivo CSV o Excel'}</strong><small>Máximo 20 MB · CSV, XLSX o XLSM</small></span>
            <span className="data-file-picker-action">Examinar</span>
          </label>

          <div className="data-options-row">
            <label className="data-option-field">
              <span>Hoja Excel</span>
              <select value={sheet} onChange={(event) => setSheet(event.target.value)} disabled={!source?.sheets.length}>
                {!source?.sheets.length && <option value="">Primera hoja / CSV</option>}
                {source?.sheets.map((name) => <option key={name} value={name}>{name}</option>)}
              </select>
            </label>
            <label className="data-option-field data-option-field--header">
              <span>Fila de encabezado</span>
              <input type="number" min="1" max="50" value={headerRow} onChange={(event) => setHeaderRow(Number(event.target.value))} />
            </label>
            <span className="data-option-placeholder">Al cambiar hoja o encabezado, vuelve a procesar el archivo.</span>
            <div className="data-upload-actions">
              {file && <button className="data-clear-button" type="button" onClick={clearFile}>Limpiar</button>}
              <button className="data-submit-button" type="submit" disabled={uploadBusy || !file}>
                {uploadBusy ? <LoaderCircle className="data-spinner" size={14} /> : <Upload size={14} />}
                {uploadBusy ? 'Preparando…' : source ? 'Actualizar copia' : 'Cargar para editar'}
              </button>
            </div>
          </div>
        </form>
        <div className="data-privacy-note"><ShieldCheck size={13} /> Acceso autenticado; la copia temporal vence tras 15 minutos de inactividad.</div>
        {error && <div className="data-error" role="alert"><AlertCircle size={15} />{error}</div>}
      </section>

      {source && (
        <>
          <section className="data-preview-card">
            <div className="data-preview-heading">
              <div><span className="section-kicker">COPIA DE TRABAJO</span><h2>{source.filename}</h2></div>
              <div className="data-preview-stats">
                <span>Filas<strong>{(editor?.total_rows ?? source.rows).toLocaleString()}</strong></span>
                <span>Columnas<strong>{columns.length.toLocaleString()}</strong></span>
              </div>
            </div>
            {editor?.changes_pending
              ? <div className="editor-state editor-state--changed"><CheckCircle2 size={15} />Cambios pendientes en la copia; el archivo original permanece intacto.</div>
              : <div className="editor-state"><ShieldCheck size={15} />Copia de trabajo lista; todavía no hay transformaciones aplicadas.</div>}
            <div className="editor-actions">
              <button className="data-clear-button" type="button" onClick={() => void handleUndo()} disabled={!editor?.can_undo || editorBusy}>
                <RotateCcw size={14} /> Deshacer última operación
              </button>
              <button className="data-clear-button" type="button" onClick={() => void handleReset()} disabled={!editor?.changes_pending || editorBusy}>Restaurar original</button>
              <button className="data-export-button" type="button" onClick={() => void handleExport()} disabled={exportBusy || editorBusy}>
                {exportBusy ? <LoaderCircle className="data-spinner" size={14} /> : <Download size={14} />}
                Descargar CSV editado
              </button>
            </div>
          </section>

          <section className="data-preview-card editor-operation-card">
            <div className="data-preview-heading"><div><span className="section-kicker">TRANSFORMACIONES PANDAS</span><h2>Herramientas de edición</h2></div></div>
            <form onSubmit={handleOperation}>
              <label className="editor-operation-select">
                <span>Operación</span>
                <select
                  value={operation}
                  onChange={(event) => {
                    setOperation(event.target.value as DataEditOperation)
                    setParameters({})
                    setError('')
                  }}
                  disabled={editorBusy || !columns.length}
                >
                  {operations.map((item) => <option value={item.value} key={item.value}>{item.label}</option>)}
                </select>
                <small>{operations.find((item) => item.value === operation)?.detail}</small>
              </label>
              {columns.length === 0
                ? <p className="editor-warning">No hay columnas disponibles para transformar.</p>
                : columns.length !== new Set(columns).size
                  ? <p className="editor-warning">Hay encabezados repetidos. Renombra o corrige esos encabezados en el archivo y vuelve a cargarlo para evitar editar una columna ambigua.</p>
                  : <div className="editor-fields">{operationFields()}</div>}
              {tableError && <div className="data-error" role="alert"><AlertCircle size={15} />{tableError}</div>}
              <button className="data-submit-button" type="submit" disabled={editorBusy || tableBusy || !columns.length || columns.length !== new Set(columns).size}>
                {editorBusy ? <LoaderCircle className="data-spinner" size={14} /> : <CheckCircle2 size={14} />}
                {editorBusy ? 'Aplicando…' : 'Aplicar a la copia'}
              </button>
            </form>
            {editor?.last_summary && <p className="editor-result" role="status">{editor.last_summary}</p>}
          </section>

          <section className="data-preview-card">
            <div className="data-preview-heading editor-table-heading">
              <div><span className="section-kicker">VISTA PAGINADA</span><h2>Hoja de trabajo</h2></div>
              <div className="data-preview-stats"><span>Total filtrado<strong>{(editor?.total_rows ?? 0).toLocaleString()}</strong></span></div>
            </div>
            <div className="data-table-toolbar">
              <label className="data-search-field"><Search size={14} /><input value={search} onChange={(event) => { setSearch(event.target.value); setPage(1) }} placeholder="Buscar en todas las columnas…" /></label>
            </div>
            {tableError && <div className="data-error" role="alert"><AlertCircle size={15} />{tableError}</div>}
            <div className="data-table-status" aria-live="polite">{tableBusy ? 'Consultando copia…' : `${(editor?.total_rows ?? 0).toLocaleString()} filas coincidentes`}</div>
            <div className="data-table-wrap">
              <table className="data-preview-table">
                <thead><tr>{columns.map((column, index) => <th key={`${column}-${index}`}>{column}</th>)}</tr></thead>
                <tbody>
                  {editor?.rows.map((row, rowIndex) => (
                    <tr key={`${page}-${rowIndex}`}>
                      {columns.map((column, columnIndex) => <td key={`${column}-${columnIndex}`} title={displayValue(row[column])}>{displayValue(row[column])}</td>)}
                    </tr>
                  ))}
                  {!tableBusy && editor && editor.rows.length === 0 && <tr><td className="data-no-results" colSpan={Math.max(columns.length, 1)}>No hay filas para mostrar.</td></tr>}
                </tbody>
              </table>
            </div>
            <div className="data-table-pagination">
              <span>Página {editor?.page ?? 1} de {editor?.total_pages ?? 0}</span>
              <div className="data-pagination-controls">
                <button type="button" aria-label="Página anterior" onClick={() => setPage((current) => Math.max(1, current - 1))} disabled={page <= 1 || tableBusy}><ChevronLeft size={15} /></button>
                <button type="button" aria-label="Página siguiente" onClick={() => setPage((current) => current + 1)} disabled={page >= (editor?.total_pages ?? 0) || tableBusy}><ChevronRight size={15} /></button>
              </div>
            </div>
          </section>

          <section className="data-preview-card editor-history-card">
            <div className="data-preview-heading"><div><span className="section-kicker">SESIÓN ACTUAL</span><h2>Historial de transformaciones</h2></div></div>
            {editor?.history.length
              ? <ol className="editor-history-list">{[...editor.history].reverse().map((entry, index) => (
                <li key={`${entry.fecha}-${index}`}><div><strong>{entry.operacion}</strong><span>{entry.columnas.join(', ') || 'Sin columnas específicas'}</span><small>{new Date(entry.fecha).toLocaleString()}</small></div><p>{entry.resultado}</p></li>
              ))}</ol>
              : <p className="editor-history-empty">Todavía no se han aplicado operaciones en esta sesión.</p>}
          </section>
        </>
      )}
    </div>
  )
}