import { useEffect, useRef, useState, type FormEvent } from 'react'
import { AlertCircle, ChevronLeft, ChevronRight, Database, Download, FileSpreadsheet, LoaderCircle, RefreshCw, Search, ShieldCheck, Upload } from 'lucide-react'

import { useAuth } from '../auth/AuthProvider'
import {
  deleteDataDataset,
  exportDataDataset,
  queryDataDataset,
  uploadDataPreview,
  type DataPreviewResponse,
  type DataQueryResponse,
} from '../api/client'
import '../styles/data-lineal.css'

const PAGE_SIZE = 25

function displayValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'object') return JSON.stringify(value) ?? String(value)
  return String(value)
}

export default function DataLinealPage() {
  const { session } = useAuth()
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const [file, setFile] = useState<File | null>(null)
  const [sheet, setSheet] = useState('')
  const [headerRow, setHeaderRow] = useState(1)
  const [preview, setPreview] = useState<DataPreviewResponse | null>(null)
  const [search, setSearch] = useState('')
  const [currentPage, setCurrentPage] = useState(1)
  const [pageData, setPageData] = useState<DataQueryResponse | null>(null)
  const [tableBusy, setTableBusy] = useState(false)
  const [tableError, setTableError] = useState('')
  const [exportBusy, setExportBusy] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const datasetId = preview?.dataset_id
    if (!datasetId || !session?.access_token) return

    const controller = new AbortController()
    const timeout = window.setTimeout(() => {
      setTableBusy(true)
      setTableError('')
      void queryDataDataset(
        datasetId,
        session.access_token,
        { search, page: currentPage, pageSize: PAGE_SIZE },
        controller.signal,
      )
        .then((result) => setPageData(result))
        .catch((requestError) => {
          if (!controller.signal.aborted) {
            setTableError(requestError instanceof Error ? requestError.message : 'No se pudo consultar la fuente.')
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
  }, [preview?.dataset_id, session?.access_token, search, currentPage])

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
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

    setBusy(true)
    try {
      const previousDatasetId = preview?.dataset_id
      const result = await uploadDataPreview(file, session.access_token, { sheet, headerRow })
      setPreview(result)
      if (previousDatasetId && previousDatasetId !== result.dataset_id) {
        void deleteDataDataset(previousDatasetId, session.access_token).catch(() => undefined)
      }
      setSheet(result.selected_sheet ?? '')
      setHeaderRow(result.header_row)
      setSearch('')
      setCurrentPage(1)
      setPageData(null)
      setTableError('')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo procesar el archivo.')
    } finally {
      setBusy(false)
    }
  }

  function clearFile() {
    if (preview && session?.access_token) {
      void deleteDataDataset(preview.dataset_id, session.access_token).catch(() => undefined)
    }
    if (fileInputRef.current) fileInputRef.current.value = ''
    setFile(null)
    setSheet('')
    setHeaderRow(1)
    setPreview(null)
    setSearch('')
    setCurrentPage(1)
    setPageData(null)
    setTableBusy(false)
    setTableError('')
    setError('')
  }

  async function handleExport() {
    if (!preview || !session?.access_token) return
    setExportBusy(true)
    setTableError('')
    try {
      const blob = await exportDataDataset(preview.dataset_id, session.access_token, search)
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      const filename = preview.filename.replace(/\.[^.]+$/, '') || 'arex'
      link.href = url
      link.download = `${filename}_export.csv`
      document.body.append(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 1_000)
    } catch (requestError) {
      setTableError(requestError instanceof Error ? requestError.message : 'No se pudo exportar la búsqueda.')
    } finally {
      setExportBusy(false)
    }
  }

  const visibleRecords = pageData?.records
    ?? (!search && currentPage === 1 ? preview?.preview.slice(0, PAGE_SIZE) ?? [] : [])
  const totalRows = pageData?.total_rows ?? (!search ? preview?.rows ?? 0 : 0)
  const totalPages = pageData?.total_pages ?? (!search && preview ? Math.ceil(preview.rows / PAGE_SIZE) : 0)
  const displayedTotalPages = Math.max(1, totalPages)
  const firstVisibleRow = totalRows ? (currentPage - 1) * PAGE_SIZE + 1 : 0
  const lastVisibleRow = totalRows ? Math.min((currentPage - 1) * PAGE_SIZE + visibleRecords.length, totalRows) : 0

  return (
    <div className="data-lineal-page">
      <header className="data-page-heading">
        <p className="eyebrow"><Database size={14} /> PRINCIPAL · EXPLORACIÓN DE FUENTES</p>
        <h1>Datos lineal</h1>
        <p>Importa una hoja de cálculo y revisa cómo AREX detecta sus columnas antes de seguir con la migración analítica.</p>
      </header>

      <form className="data-upload-card" onSubmit={(event) => void handleSubmit(event)}>
        <div className="data-card-heading">
          <div className="data-card-icon"><FileSpreadsheet size={19} /></div>
          <div>
            <h2>Importar archivo</h2>
            <p>Formatos compatibles: CSV, XLSX y XLSM · máximo 20 MB</p>
          </div>
        </div>

        <label className={`data-file-picker${file ? ' data-file-picker--selected' : ''}`}>
          <input
            ref={fileInputRef}
            accept=".csv,.xlsx,.xlsm"
            disabled={busy}
            type="file"
            onChange={(event) => {
              setFile(event.target.files?.[0] ?? null)
              setSheet('')
              setHeaderRow(1)
              setPreview(null)
              setSearch('')
              setCurrentPage(1)
              setPageData(null)
              setTableBusy(false)
              setTableError('')
              setError('')
            }}
          />
          <span className="data-file-picker-icon"><Upload size={19} /></span>
          <span className="data-file-picker-copy">
            <strong>{file?.name ?? 'Selecciona un archivo para analizar'}</strong>
            <small>{file ? `${(file.size / (1024 * 1024)).toFixed(2)} MB` : 'El archivo se procesa de forma temporal y no se conserva.'}</small>
          </span>
          <span className="data-file-picker-action">Examinar</span>
        </label>

        <div className="data-options-row">
          {preview?.sheets.length ? (
            <label className="data-option-field">
              <span>Hoja de Excel</span>
              <select value={sheet} onChange={(event) => setSheet(event.target.value)}>
                {preview.sheets.map((item) => <option key={item} value={item}>{item}</option>)}
              </select>
            </label>
          ) : <div className="data-option-placeholder">La selección de hoja estará disponible después de analizar un Excel.</div>}
          <label className="data-option-field data-option-field--header">
            <span>Fila de encabezado</span>
            <input
              max={50}
              min={1}
              type="number"
              value={headerRow}
              onChange={(event) => setHeaderRow(Math.min(50, Math.max(1, Number(event.target.value) || 1)))}
            />
          </label>
          <div className="data-upload-actions">
            {file && <button className="data-clear-button" disabled={busy} type="button" onClick={clearFile}>Limpiar</button>}
            <button className="data-submit-button" disabled={busy || !file} type="submit">
              {busy ? <LoaderCircle className="data-spinner" size={17} /> : preview ? <RefreshCw size={16} /> : <Upload size={16} />}
              {busy ? 'Procesando…' : preview ? 'Actualizar vista previa' : 'Analizar archivo'}
            </button>
          </div>
        </div>

        {error && <div className="data-error" role="alert"><AlertCircle size={17} /><span>{error}</span></div>}
        <div className="data-privacy-note"><ShieldCheck size={15} /> La API valida tu sesión; la fuente queda temporalmente en memoria y se elimina al limpiar o salir.</div>
      </form>

      {preview ? (
        <section className="data-preview-card" aria-live="polite">
          <div className="data-preview-heading">
            <div>
              <span className="section-kicker">RESULTADO REAL DE LA CARGA</span>
              <h2>{preview.filename}</h2>
            </div>
            <div className="data-preview-stats">
              <span><strong>{preview.rows.toLocaleString('es')}</strong> filas</span>
              <span><strong>{preview.columns.length.toLocaleString('es')}</strong> columnas</span>
            </div>
          </div>

          <div className="data-detected-fields">
            <span>Roles detectados</span>
            {Object.entries(preview.mapping).filter(([, column]) => column).map(([role, column]) => (
              <span className="data-role-chip" key={role}>{role}: {column}</span>
            ))}
            {!Object.values(preview.mapping).some(Boolean) && <small>No se reconocieron nombres de columna automáticamente.</small>}
          </div>

          <div className="data-preview-notice">
            <AlertCircle size={16} /> La fuente permanece disponible en memoria del backend al cambiar de módulo y se elimina con Limpiar. Si el backend se reinicia, tendrás que volver a cargar el archivo.
          </div>

          <div className="data-table-toolbar">
            <label className="data-search-field">
              <Search size={16} />
              <input
                aria-label="Buscar en todas las columnas"
                maxLength={200}
                placeholder="Buscar en todas las columnas…"
                type="search"
                value={search}
                onChange={(event) => {
                  setSearch(event.target.value)
                  setCurrentPage(1)
                  setPageData(null)
                  setTableError('')
                }}
              />
            </label>
            <button
              className="data-export-button"
              disabled={exportBusy || tableBusy}
              type="button"
              onClick={() => void handleExport()}
            >
              {exportBusy ? <LoaderCircle className="data-spinner" size={15} /> : <Download size={15} />}
              {exportBusy ? 'Preparando…' : 'Exportar CSV'}
            </button>
          </div>

          {tableError && <div className="data-error" role="alert"><AlertCircle size={17} /><span>{tableError}</span></div>}
          {tableBusy && <p className="data-table-status" role="status">Consultando registros…</p>}
          <div className="data-table-wrap">
            <table className="data-preview-table">
              <thead><tr>{preview.columns.map((column) => <th key={column} scope="col">{column}</th>)}</tr></thead>
              <tbody>
                {visibleRecords.map((row, rowIndex) => (
                    <tr key={`${currentPage}-${rowIndex}`}>
                      {preview.columns.map((column) => <td key={column} title={displayValue(row[column])}>{displayValue(row[column])}</td>)}
                    </tr>
                  ))}
                {!visibleRecords.length && !tableBusy && (
                  <tr><td className="data-no-results" colSpan={preview.columns.length}>No se encontraron registros para esta búsqueda.</td></tr>
                )}
              </tbody>
            </table>
          </div>
          <div className="data-table-pagination">
            <span>Mostrando {firstVisibleRow.toLocaleString('es')}–{lastVisibleRow.toLocaleString('es')} de {totalRows.toLocaleString('es')} filas</span>
            <div className="data-pagination-controls">
              <button
                aria-label="Página anterior"
                disabled={tableBusy || currentPage <= 1}
                type="button"
                onClick={() => {
                  setCurrentPage((page) => Math.max(1, page - 1))
                  setPageData(null)
                }}
              ><ChevronLeft size={16} /></button>
              <span>Página {currentPage.toLocaleString('es')} de {displayedTotalPages.toLocaleString('es')}</span>
              <button
                aria-label="Página siguiente"
                disabled={tableBusy || currentPage >= totalPages}
                type="button"
                onClick={() => {
                  setCurrentPage((page) => page + 1)
                  setPageData(null)
                }}
              ><ChevronRight size={16} /></button>
            </div>
          </div>
          <p className="data-preview-footnote">La búsqueda se aplica a todas las columnas y la exportación incluye todas las filas coincidentes, no solo la página visible.</p>
        </section>
      ) : (
        <section className="data-empty-card">
          <div className="data-empty-icon"><FileSpreadsheet size={23} /></div>
          <h2>Sin archivo cargado</h2>
          <p>Cuando selecciones un archivo compatible, se mostrarán sus dimensiones, los campos detectados y una muestra real de sus filas.</p>
        </section>
      )}
    </div>
  )
}
