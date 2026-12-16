import { useEffect, useRef, useState, type FormEvent } from 'react'
import { AlertCircle, Download, FileBarChart, FileSpreadsheet, LoaderCircle, ShieldCheck, Upload } from 'lucide-react'
import { Link } from 'react-router-dom'

import {
  deleteDataDataset,
  generateExecutiveReport,
  uploadDataPreview,
  type DataPreviewResponse,
  type ReportDepth,
  type ReportTemplateId,
} from '../api/client'
import { useAuth } from '../auth/AuthProvider'
import '../styles/reports.css'

const templates: Array<{ id: ReportTemplateId; label: string; description: string }> = [
  { id: 'executive_board', label: 'Executive Board', description: 'Síntesis para dirección general.' },
  { id: 'bi_study', label: 'Business Intelligence Study', description: 'Calidad de datos, medidas y relaciones.' },
  { id: 'procurement_strategy', label: 'Procurement Strategy', description: 'Lectura de compras y proveedores cuando la fuente lo permita.' },
  { id: 'inventory_intelligence', label: 'Inventory Intelligence', description: 'Lectura de inventario cuando la fuente lo permita.' },
  { id: 'strategic_research', label: 'Strategic Research', description: 'Estructura adaptable a una pregunta de investigación.' },
]

const depths: ReportDepth[] = ['Ejecutiva', 'Analítica', 'Detallada']

export default function ReportsPage() {
  const { session } = useAuth()
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const accessTokenRef = useRef(session?.access_token)
  accessTokenRef.current = session?.access_token
  const [file, setFile] = useState<File | null>(null)
  const [source, setSource] = useState<DataPreviewResponse | null>(null)
  const [company, setCompany] = useState('')
  const [project, setProject] = useState('')
  const [responsible, setResponsible] = useState('')
  const [objective, setObjective] = useState('')
  const [depth, setDepth] = useState<ReportDepth>('Analítica')
  const [templateId, setTemplateId] = useState<ReportTemplateId>('executive_board')
  const [includeAnnexes, setIncludeAnnexes] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    const datasetId = source?.dataset_id
    return () => {
      const accessToken = accessTokenRef.current
      if (datasetId && accessToken) void deleteDataDataset(datasetId, accessToken).catch(() => undefined)
    }
  }, [source?.dataset_id])

  async function handleUpload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setNotice('')
    if (!file) {
      setError('Selecciona un archivo CSV o Excel para preparar la fuente del informe.')
      return
    }
    if (!session?.access_token) {
      setError('No se encontró una sesión válida. Vuelve a iniciar sesión.')
      return
    }

    setUploading(true)
    try {
      const result = await uploadDataPreview(file, session.access_token, { sheet: '', headerRow: 1 })
      setSource(result)
      setNotice(`Fuente preparada: ${result.filename} · ${result.rows.toLocaleString('es-ES')} filas y ${result.columns.length} columnas.`)
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo procesar el archivo.')
    } finally {
      setUploading(false)
    }
  }

  async function handleGenerate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setNotice('')
    if (!source?.dataset_id) {
      setError('Carga primero un archivo CSV o Excel para generar el informe.')
      return
    }
    if (!session?.access_token) {
      setError('No se encontró una sesión válida. Vuelve a iniciar sesión.')
      return
    }

    setGenerating(true)
    try {
      const pdf = await generateExecutiveReport({
        dataset_id: source.dataset_id,
        company,
        project,
        responsible,
        objective,
        depth,
        template_id: templateId,
        include_annexes: includeAnnexes,
      }, session.access_token)
      const downloadUrl = window.URL.createObjectURL(pdf)
      const link = document.createElement('a')
      link.href = downloadUrl
      link.download = `informe_ejecutivo_arex_${project.trim().replace(/[^\w-]+/g, '_') || 'presentacion'}.pdf`
      document.body.append(link)
      link.click()
      link.remove()
      window.setTimeout(() => window.URL.revokeObjectURL(downloadUrl), 1000)
      setNotice('Informe PDF generado y descargado con las métricas calculadas sobre la fuente completa.')
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'No se pudo generar el PDF.')
    } finally {
      setGenerating(false)
    }
  }

  function clearSource() {
    if (fileInputRef.current) fileInputRef.current.value = ''
    setFile(null)
    setSource(null)
    setNotice('')
    setError('')
  }

  const selectedTemplate = templates.find((template) => template.id === templateId) ?? templates[0]

  return (
    <section className="reports-page">
      <header className="reports-heading">
        <div>
          <p className="eyebrow">AREX 2.0 · OPERACIÓN</p>
          <h1>Presentaciones y reportes</h1>
          <p>Prepara un informe ejecutivo PDF con estadísticas calculadas en Python sobre una fuente real.</p>
        </div>
        <span className="reports-status"><FileBarChart size={15} /> Exportación PDF</span>
      </header>

      <form className="reports-card" onSubmit={handleUpload}>
        <div className="reports-card-heading">
          <div className="reports-icon"><FileSpreadsheet size={19} /></div>
          <div>
            <h2>Fuente del informe</h2>
            <p>La carga se conserva temporalmente durante el análisis y se elimina al salir de esta pantalla.</p>
          </div>
        </div>
        <label className="reports-file-picker">
          <Upload size={19} />
          <span><strong>{file?.name ?? source?.filename ?? 'Seleccionar archivo CSV o Excel'}</strong><small>La hoja inicial se utiliza en libros Excel.</small></span>
          <input
            ref={fileInputRef}
            type="file"
            accept=".csv,.xlsx,.xlsm"
            disabled={uploading || generating}
            onChange={(event) => {
              setFile(event.target.files?.[0] ?? null)
              setSource(null)
              setError('')
              setNotice('')
            }}
          />
        </label>
        <div className="reports-source-actions">
          <button className="reports-button" type="submit" disabled={uploading || generating || !file}>
            {uploading ? <LoaderCircle className="reports-spin" size={15} /> : <Upload size={15} />}
            {uploading ? 'Preparando fuente…' : 'Preparar fuente'}
          </button>
          {(file || source) && <button className="reports-clear-button" type="button" onClick={clearSource} disabled={generating}>Quitar fuente</button>}
        </div>
        {source && (
          <p className="reports-source-summary">
            {source.filename}: {source.rows.toLocaleString('es-ES')} filas × {source.columns.length} columnas.
          </p>
        )}
      </form>

      <form className="reports-card" onSubmit={handleGenerate}>
        <div className="reports-card-heading">
          <div className="reports-icon"><FileBarChart size={19} /></div>
          <div>
            <h2>Configurar presentación</h2>
            <p>Define el propósito y nivel de detalle del documento.</p>
          </div>
        </div>
        <div className="reports-form-grid">
          <label className="reports-field">
            <span>Compañía</span>
            <input value={company} onChange={(event) => setCompany(event.target.value)} maxLength={140} required />
          </label>
          <label className="reports-field">
            <span>Proyecto</span>
            <input value={project} onChange={(event) => setProject(event.target.value)} maxLength={140} required />
          </label>
          <label className="reports-field">
            <span>Responsable (opcional)</span>
            <input value={responsible} onChange={(event) => setResponsible(event.target.value)} maxLength={140} />
          </label>
          <label className="reports-field">
            <span>Plantilla editorial</span>
            <select value={templateId} onChange={(event) => setTemplateId(event.target.value as ReportTemplateId)}>
              {templates.map((template) => <option key={template.id} value={template.id}>{template.label}</option>)}
            </select>
            <small>{selectedTemplate.description}</small>
          </label>
          <label className="reports-field">
            <span>Profundidad</span>
            <select value={depth} onChange={(event) => setDepth(event.target.value as ReportDepth)}>
              {depths.map((item) => <option key={item} value={item}>{item}</option>)}
            </select>
          </label>
          <label className="reports-field reports-field--wide">
            <span>Objetivo del informe</span>
            <textarea value={objective} onChange={(event) => setObjective(event.target.value)} maxLength={1000} rows={3} required />
          </label>
        </div>
        <label className="reports-checkbox">
          <input type="checkbox" checked={includeAnnexes} disabled={depth === 'Ejecutiva'} onChange={(event) => setIncludeAnnexes(event.target.checked)} />
          <span>{depth === 'Ejecutiva' ? 'El nivel ejecutivo no incluye tablas ni anexos.' : 'Incluir anexo de hasta 500 registros de muestra'}</span>
        </label>
        <p className="reports-note"><ShieldCheck size={14} /> Las métricas se calculan sobre todos los registros válidos; las filas del PDF son solo una muestra. Esta etapa usa narrativa estadística local: Gemini y los gráficos de la presentación Streamlit aún no están conectados a este flujo.</p>
        <div className="reports-footer">
          <Link to="/datos-lineal">Abrir Datos lineal</Link>
          <button className="reports-button" type="submit" disabled={generating || uploading || !source}>
            {generating ? <LoaderCircle className="reports-spin" size={15} /> : <Download size={15} />}
            {generating ? 'Generando PDF…' : 'Generar y descargar PDF'}
          </button>
        </div>
      </form>

      {error && <div className="reports-message reports-message--error" role="alert"><AlertCircle size={16} />{error}</div>}
      {notice && <div className="reports-message reports-message--success" role="status">{notice}</div>}
      {!source && <div className="reports-empty"><FileBarChart size={22} /><h2>Aún no hay una fuente cargada</h2><p>El informe se habilita después de preparar un archivo real; no se muestran datos de ejemplo.</p></div>}
    </section>
  )
}